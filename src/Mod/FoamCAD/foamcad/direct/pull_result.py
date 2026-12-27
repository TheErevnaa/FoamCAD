# SPDX-License-Identifier: LGPL-2.1-or-later
"""Explicit Pull result policies, shared by GUI, previews and agent execution.

Legacy Pull is intentionally untouched unless result_policy is supplied.
New results are native editable FeaturePython nodes, not frozen BREP snapshots.
"""
from math import isfinite
from . import stack
from .anchor import FaceSignature

POLICIES = ('new_body', 'join', 'cut', 'new_component', 'copy_face')
#: Pull options beyond a plain blind distance along the face normal. Any of
#: them turns a Modify on a solid into an explicit Join/Cut on that same body.
OPTION_KEYS = ('symmetric', 'through_all', 'thickness', 'direction', 'taper')
_AXES = {'X': (1.0, 0.0, 0.0), 'Y': (0.0, 1.0, 0.0), 'Z': (0.0, 0.0, 1.0)}


def has_options(params):
    """True when a Pull request uses any option beyond a blind normal pull."""
    return any(getattr(params.get(key), 'value', params.get(key)) not in (None, '', False, 0, 0.0)
               for key in OPTION_KEYS)


def request_options(document, params):
    """Resolve a Pull request's options into what ``extrusion`` takes."""
    from ..cad.units import to_deg, to_mm
    thickness = params.get('thickness')
    thickness = to_mm(thickness) if thickness not in (None, '', 0, 0.0) else 0.0
    if thickness < 0 or not isfinite(thickness):
        raise ValueError('Wall thickness must be positive')
    taper = params.get('taper')
    taper = to_deg(taper) if taper not in (None, '', 0, 0.0) else 0.0
    if not isfinite(taper) or abs(taper) >= 89.0:
        raise ValueError('A draft angle must lie strictly between -89 and 89 degrees')
    if taper and thickness:
        raise ValueError('A draft angle cannot combine with Wall thickness')
    return {
        'symmetric': bool(params.get('symmetric')),
        'through_all': bool(params.get('through_all')),
        'thickness': thickness,
        'direction': resolve_direction(document, params.get('direction')),
        'taper': taper,
    }


def direction_reference(document, value):
    """``(object, [subelement])`` a Direction names, or None for an axis or vector."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.lstrip('+-').upper() in _AXES or text.lower() in ('normal', 'face normal'):
        return None
    name, _, sub = text.partition('.')
    obj = document.getObject(name) if document is not None else None
    if obj is None and document is not None:
        found = document.getObjectsByLabel(name)
        obj = found[0] if len(found) == 1 else None
    if obj is None or not hasattr(obj, 'Shape') or obj.Shape.isNull():
        raise ValueError('Direction reference %r is not a shape in this document' % name)
    return obj, [sub] if sub else []


def reference_direction(obj, subs):
    """The current world direction of a Direction reference (edge, face or datum line)."""
    sub = subs[0] if subs else ''
    text = '%s.%s' % (obj.Name, sub) if sub else obj.Name
    shape = world_shape(obj)
    try:
        if sub.startswith('Face'):
            face = shape.Faces[int(sub[4:]) - 1]
            if type(face.Surface).__name__ != 'Plane':
                raise ValueError('Direction face %s is not planar' % text)
            vec = stack.outward_normal(face)
        else:
            if sub.startswith('Edge'):
                edge = shape.Edges[int(sub[4:]) - 1]
            elif not sub and len(shape.Edges) == 1:
                edge = shape.Edges[0]
            else:
                raise ValueError('Direction reference %r: name an EdgeN or FaceN' % text)
            if type(edge.Curve).__name__ not in ('Line', 'LineSegment'):
                raise ValueError('Direction edge %s is not straight' % text)
            vec = edge.Vertexes[-1].Point - edge.Vertexes[0].Point
    except (IndexError, ValueError) as exc:
        if isinstance(exc, IndexError) or 'invalid literal' in str(exc):
            raise ValueError('Direction reference %r does not exist' % text) from None
        raise
    if vec.Length < 1e-9:
        raise ValueError('The pull direction has no length')
    vec.normalize()
    return vec


def _component(v) -> float:
    """One direction component: a number, or a quantity (a direction has no unit; only its number counts)."""
    if isinstance(v, (int, float)):
        return float(v)
    for attr in ("Value", "value"):
        if hasattr(v, attr):
            return float(getattr(v, attr))
    return float(v)


def resolve_direction(document, value):
    """A world pull direction, or None for the face normal.

    Accepts an axis name (``X``, ``-Y``), ``Object.EdgeN`` (a straight edge),
    ``Object.FaceN`` (a planar face's normal), an object whose shape is one
    straight edge (a datum line), or three numbers.
    """
    import FoamApp
    if value in (None, '') or str(value).strip().lower() in ('normal', 'face normal'):
        return None
    if isinstance(value, (list, tuple)):
        if len(value) != 3:
            raise ValueError('A pull direction needs three components')
        vec = FoamApp.Vector(*(_component(v) for v in value))  # BUG-2306: unit-less quantities too
    else:
        text = str(value).strip()
        sign = -1.0 if text.startswith('-') else 1.0
        key = text.lstrip('+-').upper()
        if key in _AXES:
            vec = FoamApp.Vector(*_AXES[key]) * sign
        else:
            return reference_direction(*direction_reference(document, text))
    if vec.Length < 1e-9:
        raise ValueError('The pull direction has no length')
    vec.normalize()
    return vec


def _document_box(source, keep=()):
    """World bounding box of the visible solids of the source's document, the source and `keep`.

    BUG-4360 (as BUG-2403 for the ghost): boxing hidden Boolean stages (2000 faces each, never tessellated)
    cost 30-77 ms apiece on the pavilion, and Through all then reached bodies the user cannot see. The
    source and the Join/Cut target always count, hidden or not (a committed result hides them)."""
    import FoamApp
    box = FoamApp.BoundBox()
    names = {o.Name for o in keep if o is not None}
    for obj in getattr(source.Document, 'Objects', ()):
        if obj.Name == source.Name or (obj.Name not in names and not getattr(obj, 'Visibility', False)):
            continue
        shape = getattr(obj, 'Shape', None)
        if shape is None or shape.isNull() or not shape.Solids:
            continue
        box.add(_world_box(obj))
    box.add(_world_box(source))
    return box


def _world_box(obj):
    """`world_shape(obj).BoundBox` without copying the shape when the object has no parent frame (BUG-4360: the
    copy of the 2176-face pavilion shell cost about 0.6 s, twice per Through all)."""
    from ..cad.partdesign import container_frame  # noqa: PLC0415
    return obj.Shape.BoundBox if container_frame(obj).isIdentity() else world_shape(obj).BoundBox


def _thin_profile(face, thickness):
    """The wall ring a thin pull sweeps: the face minus its inward offset."""
    try:
        inner = face.makeOffset2D(-thickness)
    except Exception:  # noqa: BLE001 - OCCT reports a collapse as a bare failure
        raise ValueError('Wall thickness %.4g mm leaves no face to hollow' % thickness) from None
    if inner.isNull() or not inner.Faces or inner.Area >= face.Area - 1e-9:
        raise ValueError('Wall thickness %.4g mm leaves no face to hollow' % thickness)
    ring = face.cut(inner)
    if ring.isNull() or not ring.Faces:
        raise ValueError('Wall thickness %.4g mm leaves no wall' % thickness)
    return ring


def world_shape(obj):
    from ..cad.partdesign import container_frame  # noqa: PLC0415
    shape = obj.Shape.copy()
    shape.transformShape(container_frame(obj).toMatrix())
    return shape


def _is_sketch(obj):
    """A sketch, or the stand-in of one in another part (F-21-1)."""
    return 'Sketch' in obj.TypeId or hasattr(obj, 'BoundInput') and 'Sketch' in obj.BoundInput.TypeId


def _source_sketch(source):
    """The sketch a surface was made from, also when a stand-in shows that surface, or None."""
    return getattr(getattr(source, 'BoundInput', source), 'SourceSketch', None)


def _sketch_normal(source):
    """The authoring normal of a sketch, or of a sheet made from one.

    A face built from sketch wires takes its normal from the wire winding,
    which the user never chose. Positive must mean the sketch's +Z.
    """
    import FoamApp
    sketch = source if _is_sketch(source) else _source_sketch(source)
    if sketch is None or not _is_sketch(sketch):
        return None
    if len(getattr(source.Shape, 'Solids', ())):
        return None  # an imprint: its faces have a real outside
    return sketch.getGlobalPlacement().Rotation.multVec(FoamApp.Vector(0, 0, 1))


def _sketch_regions(source, targets, signatures):
    """BUG-3866: the regions of a sketch surface its edited sketch now bounds, or None.

    A Pull on a sketch surface region (M11 flange 120x80) stores the region's signature; once the sketch is
    resized (140x90) no face matches it, and the PullResult kept its old shape and went invalid. As a Pull on an
    imprint does (TI-C-003), the region its loop bounds at the same place is followed.
    """
    sketch = _source_sketch(source)
    if sketch is None or not signatures or len(getattr(source.Shape, 'Solids', ())):
        return None
    indices = stack._relink_sketch_regions(source, source.Shape, list(targets), list(signatures), sketch=sketch)
    return None if indices is None else [source.Shape.Faces[i - 1] for i in indices]


def _placed_faces(source, targets, signatures):
    """World copies of the picked faces (or sketch regions), each with its pull normal."""
    import FoamApp
    import Part
    authored = _sketch_normal(source)
    if targets:
        try:
            local_faces = stack._resolve_faces(source.Shape, targets, signatures=signatures)
        except stack.DirectEditError:
            local_faces = _sketch_regions(source, targets, signatures)
            if local_faces is None:
                raise
        transform = source.getGlobalPlacement().multiply(source.Placement.inverse())
        faces = []
        for face in local_faces:
            copy = face.copy()
            copy.transformShape(transform.toMatrix())
            faces.append(copy)
    elif _is_sketch(source):
        shape = world_shape(source)
        if not shape.Wires or any(not wire.isClosed() for wire in shape.Wires):
            raise ValueError('Select a closed sketch region')
        # Bullseye preserves inner wires as holes, rather than filling them.
        faces = list(Part.makeFace(shape.Wires, 'Part::FaceMakerBullseye').Faces)
    else:
        raise ValueError('Select planar faces or a closed sketch')
    placed = []
    for face in faces:
        if type(face.Surface).__name__ != 'Plane':
            raise ValueError('Explicit extrusion result choices require planar faces')
        normal = stack.outward_normal(face)
        if authored is not None:
            normal = FoamApp.Vector(authored)
        placed.append((face, normal))
    if not placed:
        raise ValueError('No closed region selected')
    return placed


def _pull_vector(normal, options):
    import FoamApp
    direction = options.get('direction')
    if direction is None:
        return FoamApp.Vector(normal)
    vec = FoamApp.Vector(direction)
    vec.normalize()
    if abs(vec.dot(normal)) < 1e-6:
        raise ValueError('The pull direction lies in the face plane')
    # An edge or datum line has no meaningful sense: point it to the face's
    # outside so a positive distance adds material exactly as along the normal.
    return vec if vec.dot(normal) > 0 else -vec


def copied_faces(source, targets, signatures, distance, options=None):
    """Pull a copy (Ctrl): the picked faces moved by distance, as a new sheet."""
    import FoamApp
    import Part
    options = options or {}
    if (options.get('symmetric') or options.get('through_all') or options.get('thickness')
            or options.get('taper')):
        raise ValueError('Copy face takes a distance and direction only')
    copies = []
    for face, normal in _placed_faces(source, targets, signatures):
        shift = FoamApp.Matrix()
        shift.move(_pull_vector(normal, options) * distance)
        # Move the geometry itself: a shape location would become the
        # feature's Placement when assigned and be applied twice.
        copies.append(face.transformGeometry(shift))
    return copies[0] if len(copies) == 1 else Part.makeCompound(copies)


def _drafted(face, vec, start, length, taper, tag=0):
    """A ruled, drafted prism: the face at ``start`` to its inset at ``start + length``.

    Positive ``taper`` narrows the far end, as DIRECT.PULL.CONICAL does. A
    ``tag`` marks both ends so the loft's caps can be traced (`extrusion`).
    """
    import math
    import Part
    near = stack._single_outer_wire(face, 'Pull face', 'Pull draft').copy()
    far = stack._inset_wire(face, 'Pull face', abs(length) * math.tan(math.radians(taper)),
                            'Pull draft')
    near.translate(vec * start)
    far.translate(vec * (start + length))
    if tag:
        near, far = _tagged(near, tag), _tagged(far, tag)
    try:
        return Part.makeLoft([near, far], True, True)
    except Exception as exc:  # noqa: BLE001 - OCCT reports a failed loft bare
        raise ValueError('The drafted pull failed (%s); the draft may be too steep '
                         'for the distance' % exc) from None


def _opposite_regions(source, face, normal, vec):
    """(region, source FaceN index) of the source's faces facing away from ``face``
    inside its column (Both sides + Modify)."""
    shape = world_shape(source)
    if not shape.Solids:
        return []
    column = face.extrude(vec * -(shape.BoundBox.DiagonalLength * 2.0 + 1.0))
    regions = []
    for index, other in enumerate(shape.Faces, 1):
        if type(other.Surface).__name__ != 'Plane':
            continue
        if stack.outward_normal(other).dot(normal) > -(1.0 - 1e-6):
            continue
        part = other.common(column)
        regions.extend((f, index) for f in part.Faces if f.Area > 1e-9)
    return regions


def extrusion(source, targets, signatures, distance, options=None, caps=None, target=None):
    """The prism a Pull sweeps: the picked faces, or the sketch's regions.

    ``options`` may carry ``symmetric`` (both sides of the face), ``through_all``
    (to the far side of every visible solid, the source and the target; the distance then gives
    only the side), ``thickness`` (a thin wall of that width inside the face
    boundary), ``direction`` (a world vector replacing the face normal),
    ``taper`` (a draft angle in degrees) and ``opposite`` (Both sides on the
    source body itself: the opposite faces move out by the same distance).

    With a ``caps`` dict, also fill it with ``{tool FaceK index: [source FaceN
    index, ...]}`` for every end cap of the prism swept from that source face
    (ISSUE-26): the face a pulled face becomes, whether it moved rigidly or was
    drafted, thinned or doubled. Each profile is tagged and the caps are read
    from the kernel's generated-face names, never guessed from geometry.
    """
    import FoamApp
    options = options or {}
    owners = {}

    def mark(shape, owner):
        if caps is None or owner is None:
            return shape, 0
        tag = 1000 + len(owners)
        owners[tag] = owner
        return _tagged(shape, tag), tag
    thickness = float(options.get('thickness') or 0.0)
    taper = float(options.get('taper') or 0.0)
    box = _document_box(source, (target,)) if options.get('through_all') else None
    tools = []
    placed = _placed_faces(source, targets, signatures)
    picked = [int(t[4:]) for t in targets] if len(targets or ()) == len(placed) else []
    for n, (face, normal) in enumerate(placed):
        owner = picked[n] if picked else None
        vec = _pull_vector(normal, options)
        if options.get('opposite'):
            regions = _opposite_regions(source, face, normal, vec)
            if not regions:
                raise ValueError('Both sides: the body has no opposite face behind the '
                                 'selection to pull the other way')
            for region, index in regions:
                region, tag = mark(region, index)
                tools.append(_drafted(region, -vec, 0.0, distance, taper, tag) if taper
                             else region.extrude(vec * -distance))
        if taper:
            if box is not None:
                centre = face.CenterOfMass
                spans = [(corner - centre).dot(vec) for corner in
                         (box.getPoint(i) for i in range(8))]
                low, high = min(spans), max(spans)
                lengths = (low, high) if options.get('symmetric') else \
                    ((high if distance > 0 else low),)
            else:
                lengths = (distance, -distance) if options.get('symmetric') else (distance,)
            for length in lengths:
                if abs(length) < 1e-6:
                    raise ValueError('Through all: no material lies beyond the face on that side')
                tools.append(_drafted(face, vec, 0.0, length, taper, mark(face, owner)[1]))
            continue
        profile = _thin_profile(face, thickness) if thickness > 0 else face
        if box is not None:
            centre = face.CenterOfMass
            spans = [(corner - centre).dot(vec) for corner in
                     (box.getPoint(i) for i in range(8))]
            low, high = min(spans), max(spans)
            if options.get('symmetric'):
                start, length = low, high - low
            else:
                start, length = 0.0, (high if distance > 0 else low)
            if abs(length) < 1e-6:
                raise ValueError('Through all: no material lies beyond the face on that side')
        elif options.get('symmetric'):
            start, length = -distance, 2.0 * distance
        else:
            start, length = 0.0, distance
        if abs(start) > 0.0:
            shift = FoamApp.Matrix()
            shift.move(vec * start)
            profile = profile.transformGeometry(shift)
        tools.append(mark(profile, owner)[0].extrude(vec * length))
    if not tools:
        raise ValueError('No closed region selected')
    tool = tools[0]
    for other in tools[1:]:
        tool = tool.fuse(other)
    if caps is not None:
        caps.update(_cap_owners(tool, owners))
    return tool


def _cap_owners(tool, owners):
    """``{tool FaceK: [owner, ...]}`` for the faces generated from a tagged profile
    as a whole -- a prism's or loft's two caps -- not the sides swept from its edges."""
    import re
    caps = {}
    for k in range(1, len(tool.Faces) + 1):
        name = tool.getElementMappedName(f"Face{k}") or ""
        name = name[0] if isinstance(name, tuple) else name
        if not name or re.match(r"Edge\d+;:G", name):
            continue  # unnamed, or a side face swept from a profile edge
        for tag in re.findall(r":H([0-9a-fA-F]+)", name):
            owner = owners.get(int(tag, 16))
            if owner is not None and owner not in caps.setdefault(k, []):
                caps[k].append(owner)
    return {k: v for k, v in caps.items() if v}


def _flow_volumes(ctx):
    """Names of the bodies the CFD regions hold as fluid; they fill the space around the parts."""
    from ..semantic.region import SemanticRole  # noqa: PLC0415
    regions = getattr(ctx, 'regions', None)
    names = set()
    for (key, _revision), membership in list(getattr(regions, 'memberships', {}).items()):
        region = regions.regions.get(key)
        if region is not None and region.role is SemanticRole.FLUID_VOLUME:
            names.update(ref.object_name for ref in membership.members if not ref.subelement)
    return names


def _is_enclosure(obj):
    """BUG-5144: a flow enclosure, or what a cut or join made of one. Enclosures made before 1.1.8 have no mark:
    they are known by their name and the look they were given. A mesh refinement box is no body either (BUG-5228)."""
    if hasattr(obj, 'RefinementLevel') or hasattr(obj, 'MarginXMin'):
        return True
    seen = set()
    while obj is not None and obj.Name not in seen:
        seen.add(obj.Name)
        if getattr(obj, 'FoamCADEnclosure', False) or (
                obj.Name.startswith('Enclosure') and getattr(obj, 'FoamCADTransparency', 0) == 70):
            return True
        obj = getattr(obj, 'TargetBody', None) or getattr(obj, 'Base', None)
        if not hasattr(obj, 'Name') or not getattr(getattr(obj, 'Shape', None), 'Solids', None):
            return False
    return False


def _on_screen(obj):
    while obj is not None:
        if not getattr(obj, 'Visibility', True):
            return False
        obj = obj.getParentGeoFeatureGroup()
    return True


def _solid_bodies(document, exclude=()):
    """The bodies on screen that a pulled prism could add to or cut from, also merged ones of several solids.

    An operand of another solid feature (the box under its imprint) is not a
    body any more; a sketch or datum that merely references it does not count.
    Nor does what only shows it: a component of it, the assembly it is in (F-24-8).
    BUG-5143: the source of a mirror or pattern stays a body. BUG-5144: a flow enclosure is the space around the
    bodies, not one of them.
    """
    from ..facade.dispatch import _consumes, _is_shared_topology  # noqa: PLC0415 - dispatch imports the handlers

    def kind(obj, *names):
        return any(getattr(obj, 'isDerivedFrom', lambda _name: False)(name) for name in names)

    bodies = []
    for obj in getattr(document, 'Objects', []):
        if obj.Name in exclude or kind(obj, 'App::Part') or hasattr(obj, 'BoundInput'):
            continue
        shape = getattr(obj, 'Shape', None)
        if shape is None or shape.isNull() or not shape.Solids or not hasattr(obj, 'Placement'):  # no place: a folder
            continue
        if not _on_screen(obj) or _is_enclosure(obj) or _is_shared_topology(obj):
            continue
        if any(len(getattr(getattr(user, 'Shape', None), 'Solids', ()) or ()) for user in obj.InList
               if not kind(user, 'App::Link', 'App::Part') and _consumes(user, obj)):
            continue
        bodies.append(obj)
    return bodies


def _share_wall(base, tool):
    """BUG-5132: whether two solids without common material touch over an area, not only at an edge or a corner."""
    for face in tool.Faces:
        near = face.BoundBox
        near.enlarge(1e-6)
        for other in base.Faces:
            if near.intersect(other.BoundBox) and face.common(other).Area > 1e-6:
                return True
    return False


def _grows_beside(body, base, placed, distance):
    """BUG-5146: whether `body` was pulled up from the plane of these areas to the side they are pulled to now, and
    they are no new area inside it: the very areas it was pulled from, or areas that stick out beside it. Such a
    pull builds; it is not pushed into the body."""
    used = []
    for node in [body, *body.OutListRecursive]:
        if str(getattr(node, 'ResultPolicy', 'cut')) in ('cut', 'copy_face') or getattr(node, 'UpToFace', ''):
            continue
        try:
            faces = _placed_faces(node.Source, list(node.Targets), list(node.TargetSignatures))
        except (ValueError, stack.DirectEditError):
            continue  # its sketch was edited or deleted since
        used += [(f, n * node.Distance.Value, node.Symmetric) for f, n in faces]
    again = True
    for face, normal in placed:
        way = normal * distance
        level = [f for f, w, both in used if w.Length > 0 and (both or w.dot(way) > 0)
                 and abs(abs(w.dot(way)) - w.Length * way.Length) < 1e-6 * w.Length * way.Length
                 and abs((f.CenterOfMass - face.CenterOfMass).dot(normal)) < 1e-6]
        if not level:
            return False
        start = face.copy()
        start.translate(way * (min(1e-3, way.Length / 2) / way.Length))
        if start.common(base).Area < face.Area * (1 - 1e-4):
            return True
        again = again and any(abs(f.Area - face.Area) < 1e-6 * face.Area
                              and f.common(face).Area > face.Area * (1 - 1e-6) for f in level)
    return again


def automatic_policy(document, source, targets, signatures, distance, hint=None, options=None, skip=()):
    """Modify on a sheet or sketch: which Result the pull has. Returns ``(policy, bodies)``.

    One rule (SpaceClaim/Discovery): the pull joins every body on screen it meets, across a wall or with its volume.
    It cuts only when it is pushed into bodies, that is when half of it or more lies in them, and never a body that
    grew from the same plane to the same side (`_grows_beside`: such a pull fills up), a flow volume or enclosure
    (`skip`: names), or the whole of a body. With nothing met, or only an edge or a corner, it is a new body.
    A positive symmetric pull straddles the body it starts on, so it joins that body rather than cutting it.
    """
    tool = extrusion(source, targets, signatures, distance, options, target=hint)
    candidates = [hint] if hint is not None else _solid_bodies(document, exclude=(source.Name, *skip))
    scale = max(abs(tool.Volume), 1e-9)
    overlapping, touching, inside, builds = [], [], {}, False
    for body in candidates:
        base = world_shape(body)
        try:
            common = base.common(tool).Volume
        except Exception:
            common = 0.0
        if common > scale * 1e-6:
            overlapping.append(body)
            inside[body.Name] = common / scale
            if common > abs(base.Volume) * (1 - 1e-6):
                builds = True  # the pull holds the whole body: cut, nothing of it would be left
        elif base.distToShape(tool)[0] < 1e-6 and _share_wall(base, tool):
            touching.append(body)
    # BUG-4206: a region that only clips the body (a rib drawn over a boss wall: 982 of its 3000 mm3 in
    # the wall) builds mostly outside it, so it is a boss that meets the body, not a pocket.
    if overlapping and not builds and sum(inside.values()) >= 0.5 and not (
            (options or {}).get('symmetric') and distance > 0):
        placed = _placed_faces(source, targets, signatures)
        if not any(_grows_beside(b, world_shape(b), placed, distance) for b in overlapping):
            return 'cut', overlapping
    if any(share > 1 - 1e-6 for share in inside.values()):
        raise ValueError('There is already material as far as this pull goes. Pull further to add material, or choose '
                         'Result Cut to remove it')
    if overlapping or touching:
        return 'join', overlapping + touching
    return 'new_body', []


def no_change_text(policy, same):
    """BUG-3857: a Join or Cut that leaves the target as it was, in words that say which Result does the edit.

    An inward pull with Result Join on its own body (the Result box remembers Join from an earlier use) adds
    nothing; an outward one with Cut removes nothing."""
    if same and policy == 'join':
        return ('Pull adds nothing: the pull goes into the body, and Join only adds material. To remove material, '
                'choose Result Modify or Cut')
    if same and policy == 'cut':
        return ('Pull removes nothing: the pull goes out of the body, and Cut only removes material. To add '
                'material, choose Result Modify or Join')
    return ('Pull does not change the selected target body: the pulled volume does not meet it. Check the '
            'direction and the target body, or choose Result New body')


def _material(shape):
    """The Boolean operand of a body; BUG-5216: a merged body may have several solids."""
    solids = shape.Solids
    if len(solids) == 1:
        return stack._boolean_material(shape)
    if not solids or len(shape.Faces) != sum(len(s.Faces) for s in solids):
        raise ValueError('Choose a target body made of solids only')
    import Part
    return Part.Compound([s.copy() for s in solids])


def compute(source, targets, signatures, distance, policy, target=None, options=None,
            history=None, more=()):
    """The Pull's result shape.

    With a ``history`` dict (Join/Cut only), also fill it with the face history
    of the target body: ``{target FaceN index: [result FaceK index, ...]}``
    (see `_face_history`). The operands are tagged for that, so the call that
    asks for history is not the one whose shape is stored.

    ``more``: further bodies a Join adds to the target (BUG-5141); their face histories go to
    ``history[body name]``.
    """
    options = options or {}
    if policy not in POLICIES:
        raise ValueError('Unknown Pull result policy: ' + str(policy))
    up_to = options.get('up_to')
    if up_to is None and (not isfinite(distance) or (abs(distance) < 1e-9 and not options.get('through_all'))):
        raise ValueError('Pull distance must be finite and nonzero')
    if source is None:
        raise ValueError('Pull source is missing')
    stack.check_reach(source.Shape, distance)
    if up_to is not None and policy == 'copy_face':
        raise ValueError('Copy face moves faces by a distance; it does not pull up to a target')
    if policy == 'copy_face':
        return copied_faces(source, targets, signatures, distance, options)
    if (options.get('symmetric') and not options.get('through_all') and policy in ('join', 'cut')
            and target is not None and target.Name == source.Name
            and target.Document == source.Document):
        # Both sides on the picked body itself: straddling the face would put
        # half the tool inside the material (a one-sided result). Move the
        # opposite side out by the same distance instead (SpaceClaim).
        options = dict(options, symmetric=False, opposite=True)
    same = (target is not None and target.Name == source.Name
            and target.Document == source.Document)
    caps = {} if history is not None and policy in ('join', 'cut') and same and up_to is None else None
    if up_to is not None:
        # PLAN-021 2A.6: the prism up to the target face; distance is the offset kept short of it
        if up_to[0] is None:
            raise ValueError('The pull-up-to target is missing; its object was deleted')
        tool, _faces, ahead = stack.up_to_tool(world_shape(source), targets, distance, signatures,
                                               world_shape(up_to[0]), up_to[1])
        if ahead < 0 and policy not in ('join', 'cut'):
            # BUG-3937: the prism runs back into the source body; a new body there duplicates its material
            raise ValueError('The up-to target lies behind the pulled face, inside the body, so the pull would '
                             'remove material. Choose Result Modify or Cut, or pick a target in front of the face')
    else:
        tool = extrusion(source, targets, signatures, distance, options, caps, target)
    if policy in ('join', 'cut'):
        if target is None:
            raise ValueError('Choose the target body for Join or Cut')
        base_shape = world_shape(target)
        base = _material(base_shape)
        others = [_material(world_shape(body)) for body in more]
        solids = len(base.Solids) + sum(len(o.Solids) for o in others)
        if history is not None:
            base, tool = _tagged(base, 1), _tagged(tool, 2)
            others = [_tagged(o, 3 + n) for n, o in enumerate(others)]
        result = (base.fuse([tool, *others]) if others else base.fuse(tool)) if policy == 'join' else base.cut(tool)
        if result.isNull():
            raise ValueError('Pull boolean produced a null shape; check target and intersection')
        if abs(abs(result.Volume) - abs(base.Volume)) < max(1e-8, abs(base.Volume) * 1e-12):
            raise ValueError(no_change_text(policy, same))
        from ..cad.tolerance_health import refined  # noqa: PLC0415 - BUG-2474: refine within the commit bound
        result = stack.keep_imprints(base, refined(result))
    else:
        result = tool.removeSplitter()
    if policy == 'new_body' and len(result.Solids) > 1 and not source.Shape.Solids:  # F-2-6: there is no body to grow
        raise ValueError(f'the sketch would make {len(result.Solids)} separate bodies, and one pull makes one; pick '
                         f'one closed outline of the sketch and pull them one at a time')
    if policy == 'new_body' and len(result.Solids) > 1:  # BUG-3665: two wing tips make two bodies
        raise ValueError(f'the picked faces would make {len(result.Solids)} separate new bodies; pull them one at a '
                         f'time, or choose Result Modify to grow the body they are on')
    fits = (1 <= len(result.Solids) <= solids if policy == 'join' else len(result.Solids) == solids) \
        if policy in ('join', 'cut') else len(result.Solids) == 1
    if result.isNull() or not result.isValid() or not fits:
        raise ValueError('Pull must produce one valid solid; select a connected region or target, or choose '
                         'Result New body')  # PLAN-027 RW (BUG-3580): the route that works
    if history is not None and policy in ('join', 'cut') and all(
            abs(a.Area - b.Area) <= 1e-9 * max(1.0, b.Area)
            for a, b in zip(base.Faces, base_shape.Faces)):
        # (base's FaceN must be the target's FaceN for the history to mean it)
        history.update(_face_history(result, caps or {}))
        history.update((body.Name, _face_history(result, {}, 3 + n)) for n, body in enumerate(more))
    return result


def _tagged(shape, tag):
    shape = shape.copy()
    shape.ElementMap = {}
    shape.Tag = tag
    return shape


def _face_history(result, caps, body=1):
    """Which base faces each result face came from (ISSUE-26), by index.

    The kernel's element map names every result face's sources (tag 1 = the
    target body, 2 = the tool), as `_face_lineage` reads it for CFD. A base
    face kept, trimmed or merged with a coplanar tool face is named directly.
    A pulled face is consumed by the boolean; its successors are the tool's
    caps swept from it (``caps``, `extrusion`) -- rigid, drafted, thin-walled
    or on both sides alike.
    """
    import re
    history = {}
    for k in range(1, len(result.Faces) + 1):
        name = result.getElementMappedName(f"Face{k}") or ""
        name = name[0] if isinstance(name, tuple) else name
        for face, tag in re.findall(r"(Face\d+);:(?:M;\w+;:)?H([0-9a-fA-F]+)", name):
            tag, index = int(tag, 16), int(face[4:])
            sources = [index] if tag == body else caps.get(index, []) if tag == 2 else []
            for source in sources:
                if k not in history.setdefault(source, []):
                    history[source].append(k)
    return history


def frame_now(obj):
    """The frame `obj` is placed in now (its Body's, for a PartDesign feature): what AuthoringFrame was at authoring."""
    return obj.getGlobalPlacement()


def _baked(shape, place):
    """`shape` standing at `place`, by its geometry and not by a placement of its own; itself when that moves nothing."""
    import FoamApp
    still = FoamApp.Placement()
    if place.isSame(still, 1e-12) and shape.Placement.isSame(still, 1e-12):
        return shape
    shape = shape.copy()
    shape.Placement = still
    shape.transformShape(place.toMatrix(), True)
    return shape


def container_now(obj):
    """F-21-1: the frame a result outside any Body is written in: that of the App::Parts holding the body it came
    from (its target, else its source) as they stand now, without that body's own Body. Not the result's own
    containers: a component the user puts the result in and moves would be brought back to the source."""
    from ..cad.partdesign import container_frame  # noqa: PLC0415
    held = obj.TargetBody or obj.Source
    outer = held.getParentGeoFeatureGroup()
    return container_frame(outer if outer is not None and outer.isDerivedFrom('PartDesign::Body') else held)


class PullResult:
    #: execute reads only the properties and the linked shapes (history purge, BUG-3632)
    STATE_IN_PROPERTIES = True

    def __init__(self, obj):
        obj.Proxy = self
        for kind, name in (('App::PropertyLinkGlobal', 'Source'),
                           ('App::PropertyLinkGlobal', 'TargetBody'),
                           ('App::PropertyStringList', 'Targets'),
                           ('App::PropertyStringList', 'TargetSignatures'),
                           ('App::PropertyPlacement', 'AuthoringFrame'),
                           ('App::PropertyDistance', 'Distance'),
                           ('App::PropertyEnumeration', 'ResultPolicy'),
                           ('App::PropertyBool', 'Symmetric'),
                           ('App::PropertyBool', 'ThroughAll'),
                           ('App::PropertyLength', 'Thickness'),
                           ('App::PropertyVector', 'Direction'),
                           ('App::PropertyLinkSubGlobal', 'DirectionLink'),
                           ('App::PropertyAngle', 'Taper'),
                           ('App::PropertyLinkGlobal', 'UpToTarget'),
                           ('App::PropertyString', 'UpToFace')):
            obj.addProperty(kind, name, 'Pull')
        obj.ResultPolicy = list(POLICIES)
        stack._add_frame_property(obj)
        stack._add_names_property(obj)

    @staticmethod
    def options(obj):
        """The stored Pull options; a feature saved before they existed has none.

        A direction chosen from an edge, face or datum line is re-derived from
        that reference, so it follows the reference when it moves; ``Direction``
        keeps the last value (and is the direction for an axis name).
        """
        direction = getattr(obj, 'Direction', None)
        link = getattr(obj, 'DirectionLink', None)
        # F-2-14: read inside the part the result stands in, so it turns with that part
        turn = container_now(obj).Rotation if getattr(obj, 'InContainerFrame', False) else None
        if link:
            direction = reference_direction(link[0], list(link[1]))
            stored = turn.inverted().multVec(direction) if turn is not None else direction
            if (obj.Direction - stored).Length > 1e-12:
                obj.Direction = stored
        elif turn is not None:
            direction = turn.multVec(direction)
        return {
            'symmetric': bool(getattr(obj, 'Symmetric', False)),
            'through_all': bool(getattr(obj, 'ThroughAll', False)),
            'thickness': float(getattr(getattr(obj, 'Thickness', None), 'Value', 0.0)),
            'direction': direction if direction is not None and direction.Length > 1e-12 else None,
            'taper': float(getattr(getattr(obj, 'Taper', None), 'Value', 0.0)),
            'up_to': (obj.UpToTarget, obj.UpToFace) if getattr(obj, 'UpToFace', '') else None,
        }

    def execute(self, obj):
        if obj.Targets:
            try:  # F-2-4, F-11-27: follow a moved or resized source, as the edits of a stack do
                stack._relink(obj, obj.Source.Shape)
            except stack.DirectEditError:
                if _sketch_regions(obj.Source, list(obj.Targets), list(obj.TargetSignatures)) is None:
                    raise
        result = compute(obj.Source, list(obj.Targets), list(obj.TargetSignatures),
                         obj.Distance.Value, str(obj.ResultPolicy), obj.TargetBody,
                         self.options(obj), more=list(getattr(obj, 'MoreBodies', None) or ()))
        # Keep the authoring frame stable: a later component move must not be
        # cancelled when a human changes this feature's distance.
        # A PartDesign feature's placement follows its Body, which would drop a
        # frame held as the shape's placement, so it is baked in (ISSUE-22).
        in_body = obj.isDerivedFrom('PartDesign::Feature')
        # BUG-3876: inside a Body the shape is Body-local, so the world result is brought back through the Body's
        # frame as it is now. Through the authoring frame, every later Body move was baked into the feature (the
        # Body moved twice) and the next feature's faces no longer matched: each Move Body rolled back.
        # F-21-1: outside a Body the frame was kept as the shape's placement as well, which this object's own
        # Placement replaces: in a moved App::Part the result stood at the wrong place. Results made since then
        # carry the mark and are baked in; an older one keeps the shape it was saved with.
        local = getattr(obj, 'InContainerFrame', False)
        frame = frame_now(obj) if in_body else container_now(obj) if local else obj.AuthoringFrame
        if local:
            result = _baked(result, frame.inverse().multiply(result.Placement))
        else:
            result.transformShape(frame.inverse().toMatrix(), in_body)
        obj.Shape = result

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        if 'BaseFrame' not in obj.PropertiesList:  # saved before F-2-4: the file holds the pull as it fitted
            stack._add_frame_property(obj)
            obj.BaseFrame = stack._frame_now(obj)
        stack.restore_names(obj)

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


class RemainingAreas:
    """BUG-4736: the areas of a surface no Pull has used yet.

    A sketch's areas are the faces of one surface object. A Join or Cut hid that whole object, so pulling one area
    took every other area of the sketch away. The surface keeps its faces (the Pull and other features name them);
    this feature shows the ones left, and follows the surface when its sketch is edited.
    """
    STATE_IN_PROPERTIES = True

    def __init__(self, obj):
        obj.Proxy = self
        for kind, name in (('App::PropertyLinkGlobal', 'Regions'), ('App::PropertyLinkGlobal', 'SourceSketch'),
                           ('App::PropertyStringList', 'UsedAreas'), ('App::PropertyStringList', 'UsedSignatures')):
            obj.addProperty(kind, name, 'Pull')

    def execute(self, obj):
        import Part
        source, used = obj.Regions, list(obj.UsedAreas)
        try:
            faces = stack._resolve_faces(source.Shape, used, signatures=list(obj.UsedSignatures))
        except stack.DirectEditError:
            faces = _sketch_regions(source, used, list(obj.UsedSignatures))
            if faces is None:
                return  # the used area cannot be found in the edited sketch; the Pull says so, keep what is shown
        obj.Shape = Part.Compound([f for f in source.Shape.Faces if not any(f.isSame(u) for u in faces)])

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def _keep_remaining(ctx, doc, source, targets, signatures):
    """Show the areas of `source` this Pull did not use in a `RemainingAreas` feature, if any are left."""
    from ..cad.handlers import _record, _recompute
    from ..facade.result_names import next_label
    source = getattr(source, 'BoundInput', source)
    if not targets or len(set(targets)) >= len(source.Shape.Faces):
        return
    label = next_label(doc, source.Label)
    rest = doc.addObject('Part::FeaturePython', source.Name)
    RemainingAreas(rest)
    rest.Label = label
    rest.Regions = source
    rest.SourceSketch = getattr(source, 'SourceSketch', None)
    rest.UsedAreas = targets
    rest.UsedSignatures = signatures
    home = source.getParentGeoFeatureGroup()
    if home is not None:
        home.addObject(rest)
    _recompute(ctx, rest)
    _record(ctx, rest)


def _picked(ctx, targets):
    """The faces a result-policy Pull applies to: the ones DIRECT.PULL.PLANAR
    grew from its seed (BUG-264 NEW-9: a seed was ignored here), else `faces`,
    else none (a sketch's regions)."""
    if targets is not None:
        return list(targets)
    return ['Face' + str(int(i)) for i in ctx.command.params.get('faces') or ()]


def create_automatic(ctx, targets=None):
    """Modify on a sheet or sketch: resolve Join/Cut/New body, then create."""
    from ..cad.handlers import _doc, _object, GeometryError
    from ..cad.units import to_mm
    params = dict(ctx.command.params)
    source = _object(ctx, str(params['base']))
    targets = _picked(ctx, targets)
    hint_name = params.get('target_body')
    hint = _object(ctx, str(hint_name)) if hint_name and hint_name != source.Name else None
    try:
        options = request_options(_doc(ctx), params)
        policy, bodies = automatic_policy(_doc(ctx), source, targets, None,
                                          to_mm(params['distance']), hint, options, _flow_volumes(ctx))
    except (ValueError, stack.DirectEditError) as exc:
        raise GeometryError(str(exc)) from exc
    if policy == 'cut':  # each body stays a body of its own
        for body in bodies[:-1]:
            _with_result(ctx, params, policy, body)
            create(ctx, targets, uses_up=False)
        bodies = bodies[-1:]
    _with_result(ctx, params, policy, bodies[0] if bodies else None)
    return create(ctx, targets, bodies[1:])


def _with_result(ctx, params, policy, target):
    params = dict(params, result_policy=policy, target_body=target.Name if target is not None else '')
    object.__setattr__(ctx.command, 'params', params)


def _bodies_met(ctx, base, targets):
    """BUG-5140: the bodies a face of `base`, pulled outwards, runs into, to be joined with it.

    Bodies it only comes to stand beside stay apart, as two parts that touch do. A body of another component, a
    PartDesign Body or a copy that follows `base` cannot be merged by a pull: those are named in a warning."""
    from ..cad import relation_group as rg  # noqa: PLC0415
    from ..cad.units import to_mm
    params = ctx.command.params
    distance = to_mm(params['distance'])
    names = targets or _picked(ctx, None)
    if any(int(t[4:]) > len(base.Shape.Faces) for t in names or ()):
        return []  # a face that is gone: the Pull itself says so
    if len(base.Shape.Solids) != 1 or not names or any(
            type(base.Shape.getElement(t).Surface).__name__ != 'Plane' for t in names):
        return []
    others = [b for b in _solid_bodies(_doc_of(ctx), (base.Name, *_flow_volumes(ctx)))
              if b not in base.OutListRecursive and b not in base.InListRecursive]  # BUG-5229: nor what is built on `base`
    if not others or _is_enclosure(base) or base.Name in _flow_volumes(ctx):
        return []
    tool = extrusion(base, names, None, distance, request_options(_doc_of(ctx), params))
    own = world_shape(base)
    outside = [s for s in tool.cut(own).Solids if s.Volume > 1e-6]
    met, apart = [], []
    home = getattr(base.getParentGeoFeatureGroup(), 'Name', None)
    group = rg.group_of(base)
    for body in others:
        box = _world_box(body)
        near = [s for s in outside if s.BoundBox.intersect(box)]
        if not near:
            continue
        shape = world_shape(body)
        if not any(s.common(shape).Volume > max(1e-6, s.Volume * 1e-9) for s in near):
            continue
        free = (getattr(body.getParentGeoFeatureGroup(), 'Name', None) == home
                and not any(o.TypeId.startswith(('PartDesign::', 'App::Link')) for o in (base, body))
                and (group is None or rg.group_of(body) is not group))
        (met if free else apart).append(body)
    if apart:
        ctx.warnings.append('The pulled face runs into ' + ', '.join(b.Label for b in apart)
                            + '; the bodies overlap there and stay separate bodies')
    return met


def _doc_of(ctx):
    from ..cad.handlers import _doc
    return _doc(ctx)


def create_joined(ctx, base, targets):
    """The outward Pull of a face that runs into other bodies: one body of all of them. Whether it met any."""
    from ..cad.handlers import GeometryError
    try:
        met = _bodies_met(ctx, base, targets)
    except (ValueError, stack.DirectEditError) as exc:
        raise GeometryError(str(exc)) from exc
    if met:
        _with_result(ctx, dict(ctx.command.params), 'join', base)
        create(ctx, targets, met)
    return bool(met)


def create_modify(ctx, targets=None):
    """Modify on a solid with Pull options: Join or Cut that same body.

    The side of the face the pull goes to decides: along the outward normal
    adds material, against it removes material. Through all with no distance
    goes into the body.
    """
    from ..cad.handlers import _doc, _object, GeometryError
    from ..cad.units import to_mm
    params = dict(ctx.command.params)
    source = _object(ctx, str(params['base']))
    targets = _picked(ctx, targets)
    try:
        options = request_options(_doc(ctx), params)
        distance = to_mm(params['distance'])
        face, normal = _placed_faces(source, targets, None)[0]
        side = (distance or -1.0) * _pull_vector(normal, options).dot(normal)
    except (ValueError, stack.DirectEditError) as exc:
        raise GeometryError(str(exc)) from exc
    params['result_policy'] = 'join' if side > 0 else 'cut'
    params['target_body'] = source.Name
    object.__setattr__(ctx.command, 'params', params)
    result = create(ctx, targets, _bodies_met(ctx, source, targets) if side > 0 else ())
    # Same neighbour warning as the plain Pull: options sweep a straight tool
    # too, so drafted or rounded walls are not extended either.
    from .handlers import warn_shaped_neighbours
    warn_shaped_neighbours(ctx, source, targets)
    return result


def create(ctx, targets=None, more=(), uses_up=True):
    """Create the PullResult feature of a Pull request (distance and slab options read from the request)."""
    from ..cad.handlers import _doc, GeometryError
    from ..cad.units import to_mm
    params = ctx.command.params
    doc = _doc(ctx)
    try:
        distance = to_mm(params['distance'])
        options = request_options(doc, params)
    except ValueError as exc:
        raise GeometryError(str(exc)) from exc
    return _create(ctx, targets, distance, options, direction_reference(doc, params.get('direction')), more=more,
                   uses_up=uses_up)


#: DIRECT.PULL.UP_TO takes no direction, draft, wall or symmetric option: its slab is the default one.
UP_TO_OPTIONS = {'symmetric': False, 'through_all': False, 'thickness': 0.0, 'direction': None, 'taper': 0.0}


def create_up_to(ctx, targets, up_to):
    """Create the PullResult feature of DIRECT.PULL.UP_TO; ``up_to`` = (target object, 'FaceN', offset mm), the
    offset standing in for the distance."""
    return _create(ctx, targets, float(up_to[2]), dict(UP_TO_OPTIONS), None, up_to)


def _create(ctx, targets, distance, options, reference, up_to=None, more=(), uses_up=True):
    """Create the PullResult feature from the resolved distance, options and Direction reference.

    `more`: further bodies a Join adds to the target. `uses_up`: the areas are used up by it (not yet, when the same
    pull cuts another body as well)."""
    from ..cad.handlers import _doc, _object, _record, _recompute, GeometryError
    from ..facade import EntityRef, OperationArtifact
    params = ctx.command.params
    doc = _doc(ctx)
    source = _object(ctx, str(params['base']))
    targets = _picked(ctx, targets)
    try:
        faces = stack._resolve_faces(source.Shape, targets)
        signatures = [FaceSignature.of(face).encode() for face in faces]
        policy = str(params['result_policy'])
        target_name = params.get('target_body')
        target = _object(ctx, str(target_name)) if target_name else None
        options['up_to'] = (up_to[0], up_to[1]) if up_to is not None else None
        # Fail before creating a document object; the facade owns rollback too.
        # The same run records the target's face history (ISSUE-26).
        history = {}
        tagged = compute(source, targets, signatures, distance, policy, target, options, history, more)
    except (ValueError, stack.DirectEditError) as exc:
        raise GeometryError(str(exc)) from exc
    # ISSUE-22: a Join or Cut of a feature inside a PartDesign Body is the
    # Body's next feature (a PartDesign feature), so the Body keeps its solid.
    home = (target if policy in ('join', 'cut') and target is not None else source)
    home = home.getParentGeoFeatureGroup()
    in_body = (policy in ('join', 'cut') and home is not None
               and home.isDerivedFrom('PartDesign::Body'))
    obj = doc.addObject(stack.BODY_FEATURE_TYPE if in_body else 'Part::FeaturePython',
                        str(params.get('name') or 'PullResult'))
    PullResult(obj)
    obj.Source = source
    # BUG-3581: only a Join or Cut uses (and replaces) its target; a new body beside it must not hide it.
    obj.TargetBody = target if policy in ('join', 'cut') else None
    if more:
        obj.addProperty('App::PropertyLinkListGlobal', 'MoreBodies', 'Pull')
        obj.MoreBodies = list(more)
    obj.Targets = targets
    obj.TargetSignatures = signatures
    obj.BaseFrame = stack._frame_now(obj)
    stack._record_names(obj, source.Shape)
    obj.Distance = distance
    if not in_body:
        obj.addProperty('App::PropertyBool', 'InContainerFrame', 'Pull')
        obj.InContainerFrame = True
        obj.setPropertyStatus('InContainerFrame', 'Hidden')
    obj.ResultPolicy = policy
    obj.Symmetric = options['symmetric']
    obj.ThroughAll = options['through_all']
    obj.Thickness = options['thickness']
    if options['direction'] is not None:
        obj.Direction = (options['direction'] if in_body
                         else container_now(obj).Rotation.inverted().multVec(options['direction']))
    if reference is not None:
        obj.DirectionLink = reference
    obj.Taper = options['taper']
    if up_to is not None:
        obj.UpToTarget, obj.UpToFace = up_to[0], up_to[1]
    # ISSUE-22: the result sits in the group of the body it came from, not at
    # the document root. A new body or component cannot go in a PartDesign
    # Body, which holds one solid, so it goes beside it.
    if in_body:
        stack.insert_in_body(home, obj, target if target is not None else source)
        home = None
    elif home is not None and home.isDerivedFrom('PartDesign::Body'):
        home = home.getParentGeoFeatureGroup()
    if policy == 'new_component':
        component = doc.addObject('App::Part', 'Component')
        component.Label = str(params.get('component_name') or 'Component')
        if home is not None:
            home.addObject(component)
        component.addObject(obj)
        _record(ctx, component)
    elif home is not None:
        home.addObject(obj)
    obj.AuthoringFrame = obj.getGlobalPlacement()
    # A FeaturePython node is created touched, with a null Shape. Nothing below
    # may read that Shape until the document has executed it: OCCT raises
    # "shape is invalid" on a null shape, and the artifact payload at the end of
    # this function reads obj.Shape.Volume. Recomputing here also makes a real
    # geometry failure surface as this command's GeometryError rather than as a
    # RuntimeError from an evidence line.
    _recompute(ctx, obj)
    others = [history.pop(body.Name, {}) for body in more]
    _record_lineage(ctx, doc, target, obj, tagged, history)
    for body, faces_of in zip(more, others):
        _record_lineage(ctx, doc, body, obj, tagged, faces_of)
    from ..cad.handlers import hidden_sketch_note  # noqa: PLC0415

    note = hidden_sketch_note(source) if source is not None and source is not obj else ""
    if note:  # BUG-3776: a sketch source is always hidden below; say where to find it
        ctx.warnings.append(note)
    if policy in ('join', 'cut', 'modify'):
        for body in (target, *more):
            if body is not None and body is not obj:
                body.Visibility = False
                ctx.modified.append(EntityRef('object', body.Name))
    # A solid source joined into or cut from another body stays in the
    # model (ISSUE-26); a sheet or sketch source is used up. BUG-5133: a
    # new body uses up its sketch area as well, which lay in its end face.
    if (uses_up and source is not None and source is not obj and not source.Shape.Solids
            and (policy in ('join', 'cut', 'modify') or policy != 'copy_face' and _source_sketch(source) is not None)):
        _keep_remaining(ctx, doc, source, targets, signatures)
        source.Visibility = False
    if _is_sketch(source) and uses_up:
        source.Visibility = False
    _record(ctx, obj)
    ctx.artifacts.append(OperationArtifact(kind='direct-pull-result', payload={
        'feature': obj.Name, 'source': source.Name, 'target': target.Name if target else None,
        'more_targets': [body.Name for body in more],
        'result_policy': policy, 'distance_mm': distance, 'faces': targets,
        'volume_mm3': abs(obj.Shape.Volume),
        'options': {key: (list(value) if key == 'direction' and value is not None else value)
                    for key, value in options.items() if key != 'up_to'},
        'up_to': {'target': up_to[0].Name, 'face': up_to[1]} if up_to is not None else None,
    }))


def _record_lineage(ctx, doc, target, obj, tagged, history):
    """Tell region reconciliation where the target body's faces went (ISSUE-26).

    A Join or Cut hides its target body under the new result, so the target's
    regions must move to the result's faces. The Pull's own face history is
    rung 1-2 evidence; without it every region named on the target is matched
    by resemblance and sent to review. Recorded only when the stored result is
    face-for-face the shape the history was read from (the tagged run).
    """
    from ..semantic.region import TopologicalEntityRef
    if target is None or not history:
        return
    faces, expected = obj.Shape.Faces, tagged.Faces
    if len(faces) != len(expected) or any(
            abs(a.Area - b.Area) > 1e-6 * max(1.0, b.Area) for a, b in zip(faces, expected)):
        return
    if len(target.Shape.Faces) < max(history):
        return
    for index, successors in history.items():
        key = str(TopologicalEntityRef(target.Name, f"Face{index}", doc.Name))
        ctx.lineage[key] = [str(TopologicalEntityRef(obj.Name, f"Face{k}", doc.Name))
                            for k in sorted(successors)]
