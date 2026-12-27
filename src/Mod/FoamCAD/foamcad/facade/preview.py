# SPDX-License-Identifier: LGPL-2.1-or-later
"""Exact geometry and governed plan previews in an isolated native document.

Only explicitly admitted operations with no external side effects are run. The
source document, undo stack, semantic state and journal are never scratch space.
"""
from copy import deepcopy
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import replace

from ..cad.handlers import GeometryError
from ..cad.tolerance_health import valid_in_own_frame  # noqa: E402 - BUG-2497: the one validity rule
from .dispatch import Facade, top_level_objects
from .envelope import CommandResult, ExecutionMode, OperationArtifact, LifecycleState

GEOMETRY_COMMANDS = frozenset({
    'CFD.ENCLOSURE.BOX', 'CFD.ENCLOSURE.CYLINDER', 'CFD.ENCLOSURE.SPHERE', 'CFD.ENCLOSURE.CUSTOM',
    'CFD.SUBTRACT_OBSTACLE', 'CFD.EXTRACT_PREPARED',
    'CAD.PRIMITIVE.CREATE', 'CAD.DATUM.CREATE', 'CAD.DATUM.EDIT', 'CAD.SKETCH.CONSTRAIN', 'CAD.PAD', 'CAD.REVOLVE',
    'CAD.BOOLEAN.FUSE', 'CAD.BOOLEAN.CUT', 'CAD.BOOLEAN.COMMON', 'CAD.BODY.MERGE',
    'CAD.FILLET', 'CAD.FILLET.VARIABLE', 'CAD.CHAMFER', 'CAD.DRAFT',
    'CAD.FEATURE.SET', 'CAD.POCKET', 'CAD.HOLE', 'CAD.SWEEP', 'CAD.LOFT',
    'CAD.SHELL', 'CAD.MIRROR', 'CAD.PATTERN.LINEAR', 'CAD.PATTERN.CIRCULAR', 'CAD.PATTERN.DRIVEN',
    # PLAN-029 D3: link arrays preview in their panels before Done.
    'CAD.PATTERN.LINK_LINEAR', 'CAD.PATTERN.LINK_CIRCULAR', 'CAD.PATTERN.LINK_PATH', 'CAD.PATTERN.LINK_POINT',
    'CAD.PATTERN.LINK_EDIT',
    'CAD.SURFACE.FILL', 'CAD.SURFACE.NETWORK', 'CAD.SURFACE.BLEND', 'CAD.SURFACE.SEW', 'CAD.SURFACE.MATCH',
    'CAD.SURFACE.EDIT', 'CAD.SURFACE.SYMMETRIC',
    'CAD.SURFACE.EXTEND', 'CAD.SURFACE.TRIM', 'CAD.SURFACE.OFFSET', 'CAD.SURFACE.THICKEN', 'CAD.ASSEMBLY.PLACE',
    # B3 (SF-3/5/6): boundary, ruled, planar and profile surfaces; untrim, delete face, rebuild, NURBS, orient.
    'CAD.SURFACE.BOUNDARY', 'CAD.SURFACE.RULED', 'CAD.SURFACE.PLANAR', 'CAD.SURFACE.PROFILE',
    'CAD.SURFACE.UNTRIM', 'CAD.SURFACE.DELETE_FACE', 'CAD.SURFACE.REBUILD', 'CAD.SURFACE.TO_NURBS',
    'CAD.SURFACE.ORIENT',
    # PLAN-021 A5-02: the mate card previews the solved assembly on the private copy before Mate commits.
    'CAD.ASSEMBLY.MATE.CREATE',
    # PLAN-021 A5-33: BIM elements with geometry preview in their panels before Done.
    'CAD.BIM.WALL', 'CAD.BIM.STRUCTURE', 'CAD.BIM.OPENING', 'CAD.BIM.ROOF', 'CAD.BIM.STAIRS',
    # B1: solid features.
    'CAD.RIB', 'CAD.SCALE', 'CAD.THREAD', 'CAD.DOME', 'CAD.SPLIT_LINE', 'CAD.WRAP', 'CAD.BOUNDARY.BOSS',
    # B4 (SF-9): surface body move / rotate / scale, fairing, bend / twist / lattice, flatten.
    'CAD.SURFACE.TRANSFORM', 'CAD.SURFACE.FAIR', 'CAD.SURFACE.DEFORM', 'CAD.SURFACE.FLATTEN',
    # SM-46: curve results are edge-only shapes, which the staging below keeps
    # eligible; the Surface tab's curve panels preview them live.
    'CAD.CURVE.CREATE', 'CAD.CURVE.PROJECT', 'CAD.CURVE.INTERSECT', 'CAD.CURVE.BLEND',
    'CAD.CURVE.EDIT', 'CAD.CURVE.STYLE', 'CAD.SURFACE.SWEEP2','CAD.CURVE.OFFSET', 'CAD.CURVE.TRIM', 'CAD.CURVE.ON_SURFACE',
    # PLAN-021 A4-19: section curves cut through an existing (imported) mesh or body at stations; one
    # in-document curve feature, nothing written, no mesh generated.
    'CAD.CURVE.MESH_SECTION',
    # FT-15: datums and curves from references or a points file (no write, no network).
    'CAD.DATUM.MEAN_PLANE', 'CAD.DATUM.BBOX', 'CAD.CURVE.COMPOSITE', 'CAD.CURVE.FROM_FILE',
    'DIRECT.PULL.PLANAR', 'DIRECT.PULL.CYLINDRICAL', 'DIRECT.PULL.SKETCH_REGION',
    'DIRECT.PULL.UP_TO', 'DIRECT.PULL.CONICAL', 'DIRECT.PULL.REVOLVE',
    'DIRECT.PULL.SWEEP', 'DIRECT.PULL.EDGE_ROUND', 'DIRECT.SECTION_EDIT',
    'DIRECT.MOVE.FACE', 'DIRECT.MOVE.BODY', 'DIRECT.MOVE.COMPONENT',
    'DIRECT.OFFSET.FACE', 'DIRECT.FILL.HOLE', 'DIRECT.FILL.FACE_SET',
    'DIRECT.FILL.ROUND', 'DIRECT.FILL.LOOP_PATCH', 'DIRECT.SPLIT.BODY',
    'DIRECT.SPLIT.FACE', 'DIRECT.IMPRINT', 'DIRECT.REPLACE_FACE.ANALYTIC', 'DIRECT.REPLACE_FACE.NURBS',
    'DIRECT.SHELL', 'DIRECT.COMBINE.MERGE', 'DIRECT.COMBINE.SUBTRACT',
    'DIRECT.COMBINE.INTERSECT',
    # In-document repairs and region bodies: no file or network side effects.
    'PREP.SEW', 'PREP.REMOVE_DUPLICATES', 'PREP.REMOVE_EXTRA_EDGES',
    'PREP.SIMPLIFY', 'PREP.MERGE_FACES', 'PREP.FIX_INEXACT_EDGES', 'PREP.CAP_OPENING',
    # D-B049-1: their docks preview (commands_repair), and a refused preview read "Cancelled: Preview is not available"
    'PREP.FILL_HOLES', 'PREP.FIX_TOPOLOGY',
    # CF-1/CR-11: each reports a prep_review (deviation, volume, unresolved) before Apply.
    'PREP.AUTO', 'PREP.FIX', 'PREP.WRAP.ENVELOPE', 'PREP.REMOVE_SMALL', 'PREP.DEFEATURE.HOLE', 'PREP.DEFEATURE.FILLET',
    'CFD.ROTATING_REGION', 'CFD.POROUS_REGION', 'CFD.OVERSET_REGION',
    'CFD.REFINEMENT_VOLUME',
    # CF-7: domain cuts run in the document only (no file or network side effects).
    'CFD.SYMMETRY_CUT', 'CFD.PERIODIC_SECTOR', 'CFD.MIDSURFACE',
})

# These operations report a plan rather than a shape. Keep the admission list
# explicit: a new handler may write a file or contact an external service, and
# a preview must never discover that by executing it.
PLAN_COMMANDS = frozenset({
    'DIRECT.SELECT.RULE', 'PREP.DEFEATURE.RULE', 'PREP.ORIENT_FIX',
    'SEM.BULK_RENAME',
})


def global_placement(obj):
    """App::Link has Placement but not Part::Feature.getGlobalPlacement."""
    getter = getattr(obj, 'getGlobalPlacement', None)
    if getter is not None:
        return getter()
    placement = getattr(obj, 'Placement', None)
    if placement is None:  # BUG-5169: a folder (a Symmetry / Pattern group) moves nothing
        import FoamApp

        return FoamApp.Placement()
    visited = set()
    while True:
        if obj.Name in visited:
            raise ValueError('Cyclic placement ownership in preview')
        visited.add(obj.Name)
        # InList names a parent once per link: a Body holds its last feature in Group and in Tip
        parents = {parent.Name: parent for parent in obj.InList
                   if hasattr(parent, 'Placement') and obj in getattr(parent, 'Group', ())}
        if not parents:
            return placement
        if len(parents) != 1:
            raise ValueError('Ambiguous component ownership in preview')
        obj, = parents.values()
        placement = obj.Placement.multiply(placement)


def _emptied(parent):
    """`parent` is a Body with a last feature, or a Boolean in one: it stands for its inputs also when a cut took all
    of its material, where the inputs (the tool of the cut among them) are not the result."""
    return (parent.TypeId == 'PartDesign::Boolean'
            or parent.TypeId == 'PartDesign::Body' and parent.Tip is not None)


def _only_follows(parent, obj):
    """BUG-5009, 5015: `parent` takes a number from `obj` by an expression, or its place by its attachment, and has no
    other link to it: it does not stand for it."""
    if not getattr(parent, 'ExpressionEngine', None) and not getattr(parent, 'AttachmentSupport', None):
        return False
    for name in parent.PropertiesList:
        if name == 'AttachmentSupport' or 'Link' not in parent.getTypeIdOfProperty(name):
            continue
        value = getattr(parent, name)
        for item in value if isinstance(value, (list, tuple)) else (value,):
            if item is obj or isinstance(item, tuple) and obj in item:
                return False
    return True


def _only_reads(parent, obj):
    """BUG-5151, 5157: `parent` only takes faces (a Thicken's Source) or an axis line (a link array's AxisEdge) from
    `obj`, which stays on screen beside it."""
    reads = {'AxisEdge', 'Axis2Edge'}
    if 'Source' in getattr(parent, 'PropertiesList', ()) and parent.getGroupOfProperty('Source') == 'Thicken':
        reads.add('Source')
    used = set()
    for name in getattr(parent, 'PropertiesList', ()):
        if 'Link' not in parent.getTypeIdOfProperty(name):
            continue
        value = getattr(parent, name)
        for item in value if isinstance(value, (list, tuple)) else (value,):
            if item is obj or isinstance(item, tuple) and obj in item:
                used.add(name)
    return bool(used) and used <= reads


def _world_shape(obj):
    """Copy a native shape into document coordinates, including parent parts."""
    shape = obj.Shape.copy()
    shape.transformShape(global_placement(obj).multiply(obj.Placement.inverse()).toMatrix())
    return shape


def _plane_rectangle(obj):
    """The face a datum plane is shown as: centre and half sizes in its own frame, placed in its parent's."""
    import FoamApp
    import Part

    cx, cy, hw, hh = obj.DisplayExtents
    corners = [FoamApp.Vector(cx + u * hw, cy + v * hh, 0) for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1), (-1, -1))]
    face = Part.Face(Part.makePolygon(corners))
    face.Placement = obj.Placement
    return face


from ..direct.ghost import GHOST_COMMANDS, ghost_pieces  # noqa: E402,F401 - BUG-2403 stage 1, re-exported


def _geometry_artifact(obj_name, shape, cache, *, role=None, volume=None):
    """Serialize an isolated exact shape with optional Pull material role (`volume`: |volume| if already known)."""
    import FoamApp

    local = shape.copy()
    placement = local.Placement
    local.Placement = FoamApp.Placement()
    geometry_key, inventor = cache.encode(local)
    payload = {
        'object': obj_name, 'inventor': inventor, 'geometry_key': geometry_key,
        'placement': {'position': list(placement.Base),
                      'rotation': list(placement.Rotation.Q)},
        'volume': abs(local.Volume) if volume is None else volume,
    }
    if role is not None:
        payload['role'] = role
    return OperationArtifact(kind='geometry-preview', payload=payload)


def _mesh_artifact(obj):
    """Inventor text of a Mesh object's facets as a geometry-preview artifact (BUG-731)."""
    import os
    import tempfile

    mesh = obj.Mesh
    if not mesh.CountFacets:
        return None
    handle, path = tempfile.mkstemp(suffix='.iv')
    os.close(handle)
    try:
        mesh.write(path)
        with open(path, 'r', encoding='utf-8', errors='replace') as stream:
            inventor = stream.read()
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    placement = obj.Placement
    return OperationArtifact(kind='geometry-preview', payload={
        'object': obj.Name, 'inventor': inventor,
        'geometry_key': 'mesh:' + obj.Name + ':' + str(mesh.CountFacets),
        'placement': {'position': list(placement.Base), 'rotation': list(placement.Rotation.Q)},
        'volume': abs(float(mesh.Volume)) if mesh.isSolid() else 0.0,
    })


_PULL_COMMANDS = ('DIRECT.PULL.PLANAR', 'DIRECT.PULL.SKETCH_REGION', 'DIRECT.OFFSET.FACE')
_PANEL_REPORTS = ('thicken_report', 'prep_review', 'autoprep_report', 'defeature_features', 'wrap_report',
                  'curve_blend', 'match_report', 'sew_report',  # D5: the comb / seam / free-edge read-outs
                  'style_spline')  # M7 D-B042-5: Style Spline's comb for the actions that do not drag poles


def _pull_resolution(command, result):
    """The policy and target the Pull actually used.

    Modify on a sheet or sketch resolves Join/Cut/New body inside the handler,
    so the request's own ``result_policy`` is not the answer; the handler's
    ``direct-pull-result`` artifact is. Returns ``None`` for a Pull that made
    no result feature of that kind (a sketch Pad requested without a policy).
    """
    for artifact in reversed(result.artifacts):  # the last one: the result feature read below
        if artifact.kind == 'direct-pull-result':
            return (str(artifact.payload.get('result_policy')),
                    artifact.payload.get('target') or None)
    if command.command_id in ('DIRECT.PULL.PLANAR', 'DIRECT.OFFSET.FACE'):
        return (str(command.params.get('result_policy', 'modify')),
                command.params.get('target_body') or None)
    return None


def _pull_results(result):
    """BUG-5141: ``[(policy, target, further joined bodies, feature)]`` of the pull results: several when one pull
    cuts several bodies."""
    return [(str(a.payload.get('result_policy')), a.payload.get('target') or None,
             tuple(a.payload.get('more_targets') or ()), str(a.payload.get('feature')))
            for a in result.artifacts if a.kind == 'direct-pull-result']


def _pull_difference_artifacts(staged, result, command, before, cache, resolution=None, more=(), feature=None,
                               members=None):
    """Partition a planar Pull result into exact, non-overlapping material.

    This uses the disposable document only. It refuses an unverifiable split
    instead of presenting a full resulting body as if all of it were new.
    """
    if not result.created:
        raise ValueError('Pull preview has no result feature')
    feature = staged.getObject(feature or result.created[-1].identifier)
    if feature is None or feature.Shape.isNull():
        raise ValueError('Pull preview result is missing its evaluated solid')
    policy, target_name = resolution or _pull_resolution(command, result)
    from ..direct import stack  # noqa: PLC0415
    matrix = None
    if policy == 'modify':
        # DirectEdit copies its Base.Shape into a stack node at document root.
        # A Base inside App::Part has no matching parent on that node, so its
        # effective world frame is the Base's parent frame, not the node's.
        source = staged.getObject(str(command.params.get('base')))
        if source is None:  # BUG-4220: a repeat Pull folded the picked node away (D21); the new node sits on its base
            source = stack.base_object(feature)
        after = feature.Shape.copy()
        matrix = global_placement(source).multiply(source.Placement.inverse()).toMatrix()
        after.transformShape(matrix)
    else:
        after = _world_shape(feature)
    linked = _member_pieces(staged, feature, members) if policy == 'modify' and members else ()
    # A pulled copy of a face (Ctrl) is a sheet, not a solid. BUG-2403: the edit's own isValid of this result
    # (stack.compute_pull_planar, memo-marked) is the preview's one validity decision; it is not repeated here.
    if (not (stack.known_valid(after) or valid_in_own_frame(after))
            or (not after.Solids and policy != 'copy_face')):
        raise ValueError('Pull preview result is not a valid solid')
    reference_name = str(
        target_name if policy in ('join', 'cut') else command.params.get('base'))
    original = before.get(reference_name)
    if original is None and staged.getObject(reference_name) is not None:
        # A target chosen by the handler was not known in advance. A Join/Cut
        # result is a new feature, so the target's shape is still the input.
        original = _world_shape(staged.getObject(reference_name))
    if more:
        original = original.fuse([_world_shape(staged.getObject(name)) for name in more])
    # (role, object, shape, |volume| if known, validate): only material made here is validated
    if linked:
        pieces = linked
    elif policy in ('new_body', 'new_component', 'copy_face'):
        pieces = (('added', feature.Name, after, None, False),)
        if original is not None and not original.isNull() and original.Solids:
            pieces = (('original', reference_name, original, None, False),) + pieces
    elif original is None or original.isNull() or not original.Solids:
        raise ValueError('Pull preview needs a solid source or target')
    else:
        pieces = None
        if policy == 'modify':
            pieces = _slab_pieces(stack.pull_slabs(feature.Shape), matrix, reference_name, feature.Name,
                                  original, after)
        if pieces is None and len(original.Faces) > SPLIT_MAX_FACES:
            pieces = (('result', feature.Name, after, stack.known_volume(feature.Shape), False),)  # BUG-2403: no Boolean
        if pieces is None:
            try:
                pieces = (_one_boolean_pieces(reference_name, feature.Name, original, after)
                          or _boolean_pieces(reference_name, feature.Name, original, after))
                if command.command_id == 'DIRECT.OFFSET.FACE' and any(
                        check and not shape.isNull() and not shape.isValid() for _r, _n, shape, _v, check in pieces):
                    raise ValueError('Pull preview material difference is invalid')
            except (ValueError, RuntimeError):  # Part.OCCError is a RuntimeError
                if command.command_id != 'DIRECT.OFFSET.FACE':
                    raise
                # BUG-5231: Booleans of a freeform face do not add up exactly: show the result whole, uncoloured
                pieces = (('result', feature.Name, after, stack.known_volume(feature.Shape), False),)
        if len(pieces) == 1 and pieces[0][0] == 'result':
            pieces = pieces + _tool_pieces(staged, command, reference_name, feature.Name, policy)
    artifacts = []
    for role, name, shape, volume, validate in pieces:
        if volume is None:
            volume = abs(shape.Volume) if not shape.isNull() else 0.0
        if shape.isNull() or (volume < 1e-9 and not (policy == 'copy_face' and role == 'added')):
            continue
        if validate and not shape.isValid():
            raise ValueError('Pull preview material difference is invalid')
        if role == 'original' and shape is original:
            artifacts.append(_unchanged_artifact(name, volume))  # the view already draws it (BUG-2403)
            artifacts.extend(_unchanged_artifact(other, None) for other in more)
            continue
        artifacts.append(_geometry_artifact(name, shape, cache, role=None if role == 'result' else role,
                                            volume=volume))
    return artifacts


#: BUG-2403: above this many faces a Pull with no slab record (planes continued, neighbours followed, Join/Cut,
#: a slab that does not account for the change) is previewed as its exact result, uncoloured, instead of being split
#: into kept/added/removed by whole-body Booleans: on the pavilion (2172 faces) one such Boolean took 236 s.
SPLIT_MAX_FACES = 500


def _tool_pieces(staged, command, reference_name, feature_name, policy=None):
    """BUG-2403: the add/cut cue over a result shown whole: the edit's tool shape (the stage-1 ghost, one sweep of
    the picked faces, no Boolean) coloured as added or removed material. It is the tool, not the exact difference:
    where the edit also merged or trimmed neighbours (door jamb +437.2 mm) the uncoloured result is the authority."""
    known = {'join': 'added', 'cut': 'removed'}.get(policy)  # a sketch area's sweep does not know it (BUG-5221)
    tool = [(known or role, shape) for role, shape in ghost_pieces(staged, command.command_id, command.params)]
    return tuple((role, feature_name if role == 'added' else reference_name, shape, None, False)
                 for role, shape in tool if role in ('added', 'removed'))


def _unchanged_artifact(obj_name, volume):
    """BUG-2403: the 'original' piece when it is the source body itself, unchanged. Nothing is tessellated (2.4 s
    on the pavilion): the display keeps the body's own view on screen instead of hiding it under the overlay."""
    return OperationArtifact(kind='geometry-preview', payload={
        'object': obj_name, 'inventor': '', 'geometry_key': None, 'placement': None, 'volume': volume,
        'role': 'original', 'unchanged': True})


def _linked_copy(obj):
    """`obj` shows another object again: a link, or an element of a link array."""
    return obj.isDerivedFrom('App::Link') or obj.TypeId == 'App::LinkElement'


def _standing_shapes(staged):
    """BUG-3756: `{name: (shape, world matrix)}` of the copied Part features before the command runs on the copy.
    BUG-4988, 4997: and of the linked copies."""
    standing = {}
    for obj in staged.Objects:
        try:
            if (obj.isDerivedFrom('Part::Feature') or _linked_copy(obj)) and not obj.Shape.isNull():
                standing[obj.Name] = (obj.Shape, tuple(global_placement(obj).toMatrix().A))
        except Exception:  # noqa: BLE001 - an object that cannot answer is drawn as before
            continue
    return standing


def _part_of(obj):
    """The App::Part (or assembly) `obj` is held in, or None."""
    getter = getattr(obj, 'getParentGeoFeatureGroup', None)
    parent = getter() if getter is not None else None
    return parent if parent is not None and parent.isDerivedFrom('App::Part') else None


def _out_of_sight(obj, before):
    """BUG-4988, 5004: `obj` is hidden, or a Body or App::Part that holds it is. Outside a part only an object of
    `before` (names) counts as hidden itself: what the command makes is drawn."""
    if not getattr(obj, 'Visibility', True) and (obj.Name in before or _part_of(obj) is not None):
        return True
    while obj is not None:
        obj = getattr(obj, 'getParentGeoFeatureGroup', lambda: None)()
        if obj is not None and not getattr(obj, 'Visibility', True):
            return True
    return False


def _untouched(obj, shape, standing):
    """Whether the command left `obj` as it was copied: the very same TShape at the same place. On the pavilion three
    bodies the tool did not touch cost 15 s of BRep text, Inventor text and Volume; their own view already shows
    them."""
    before = standing.get(obj.Name)
    if before is None:
        return False
    known, matrix = before
    return (known.isPartner(shape) and known.Orientation == shape.Orientation
            and tuple(global_placement(obj).toMatrix().A) == matrix)


def _stood_beside(parent, obj, before, hidden_before):
    """BUG-5195: `parent` was in the model before the command, `obj` was shown beside it and `parent` uses only faces or
    edges of it (a Thicken): it does not stand for `obj`. A Boolean stands for its inputs, a Body for its features."""
    if (parent.Name not in before or obj.Name not in before or obj.Name in hidden_before
            or not getattr(obj, 'Visibility', True) or _emptied(parent)):
        return False
    subs = []
    for name in parent.PropertiesList:
        if 'Link' in parent.getTypeIdOfProperty(name):
            value = getattr(parent, name)
            for item in value if isinstance(value, list) else (value,):
                if item is obj:
                    return False
                if isinstance(item, tuple) and item and item[0] is obj:
                    subs.append(item[1])
    return bool(subs) and all(subs)


def _group_shapes(obj):
    """BUG-5213, 5215: `{name: world shape}` of the shown members of the Symmetry / Pattern group `obj` is in: a Pull
    on one member changes them all."""
    from ..cad import relation_group  # noqa: PLC0415
    from ..cad.group_input import shown_members  # noqa: PLC0415

    group = relation_group.group_of(obj)
    return {m.Name: _world_shape(m) for m in shown_members(group)} if group is not None else {}


def _member_pieces(staged, feature, members):
    """The pieces of every member of the group `feature` is the edited source of (`members`: `_group_shapes` before)."""
    from ..direct import stack  # noqa: PLC0415

    now = _group_shapes(feature)
    pieces = ()
    for name, original in members.items():
        own = name if name in now else feature.Name  # the source: its result took its place
        after = now.get(own)
        if after is None or not original.Solids or not after.Solids:
            continue
        if len(original.Faces) > SPLIT_MAX_FACES:
            pieces += (('result', own, after, stack.known_volume(after), False),)
        else:
            pieces += (_one_boolean_pieces(name, own, original, after) or _boolean_pieces(name, own, original, after))
    return pieces


def _one_boolean_pieces(reference_name, feature_name, original, after):
    """BUG-2403: a Pull that only adds material (the result holds the whole body) or only removes it (the body
    holds the whole result) by one Boolean of the whole body with the result instead of three: the paths that
    build no slab (planes continued, neighbours followed, Join/Cut results). The kept piece is the body (adds) or
    the result (removes); the other is `after - original` or `original - after`. None when the volumes show a
    mixed change (then `_boolean_pieces`)."""
    from ..direct import stack  # noqa: PLC0415
    before_mm3 = stack.known_volume(original)
    before_mm3 = abs(original.Volume) if before_mm3 is None else before_mm3
    after_mm3 = stack.known_volume(after)
    after_mm3 = abs(after.Volume) if after_mm3 is None else after_mm3
    adds = after_mm3 > before_mm3
    piece = after.cut(original) if adds else original.cut(after)
    piece_mm3 = abs(piece.Volume)
    tolerance = max(1e-6, before_mm3 * 1e-8, after_mm3 * 1e-8)
    if abs(piece_mm3 - abs(after_mm3 - before_mm3)) > tolerance:
        return None     # material went both ways: the three-way split
    return (('original', reference_name, original if adds else after, before_mm3 if adds else after_mm3, False),
            ('added' if adds else 'removed', feature_name if adds else reference_name, piece, piece_mm3, True))


def _boolean_pieces(reference_name, feature_name, original, after):
    """Retained, added and removed material by three Booleans of the whole body with the result: the Pull paths
    that build no slab (planes continued, neighbours followed, Join/Cut results). Seconds to minutes on a large
    B-spline body (BUG-2403)."""
    retained = original.common(after)
    added = after.cut(original)
    removed = original.cut(after)
    # A split that loses material is not a trustworthy visualization.
    volumes = [abs(s.Volume) for s in (original, after, retained, added, removed)]
    tolerance = max(1e-6, volumes[0] * 1e-8, volumes[1] * 1e-8)
    if (abs(volumes[2] + volumes[3] - volumes[1]) > tolerance
            or abs(volumes[2] + volumes[4] - volumes[0]) > tolerance):
        raise ValueError('Pull preview material difference is inconsistent')
    return (('original', reference_name, retained, volumes[2], True),
            ('added', feature_name, added, volumes[3], True),
            ('removed', reference_name, removed, volumes[4], True))


def _slab_pieces(known, matrix, reference_name, feature_name, original, after):
    """BUG-2403: the material a slab-path Pull adds or removes, from the slabs the edit built (`stack.pull_slabs`),
    or None (no slab record for this result).

    A pull out keeps the whole body and adds the slabs outside it; a pull in keeps the result and removes the slabs
    inside the body. When the edit's own volumes show the slabs lie wholly outside (in) the body, the slabs are that
    material and no Boolean runs; otherwise one Boolean of the slabs with the body cuts it out."""
    if known is None:
        return None
    slabs, adds, before_mm3, after_mm3, slab_mm3, faces_before = known
    if len(original.Faces) != faces_before:     # the record is for this result, so for this body: a cheap sanity test
        return None
    tolerance = max(1e-6, before_mm3 * 1e-8, after_mm3 * 1e-8)
    from ..direct import stack  # noqa: PLC0415
    shown_mm3 = stack.known_volume(original)
    shown_mm3 = abs(original.Volume) if shown_mm3 is None else shown_mm3
    if abs(shown_mm3 - before_mm3) > tolerance:
        # BUG-3546: a Modify Pull on a Pull node merges into that node's stack, so the edit pulls the stack's own
        # base (Battery +10 +40 -39 is one pull of +11 on Battery) and its slabs are measured from that base, not
        # from the body on screen (Battery +50). Its slabs are not this body's change: the Boolean paths split it.
        return None
    moved = []
    for slab in slabs:
        slab = slab.copy()
        if matrix is not None:
            slab.transformShape(matrix)
        moved.append(slab)
    change = abs(after_mm3 - before_mm3)
    if abs(change - slab_mm3) <= tolerance:
        piece, piece_mm3, validate = moved[0], slab_mm3, False
        if len(moved) > 1:
            import Part  # noqa: PLC0415
            piece = Part.Compound(moved)
    else:
        tool = moved[0] if len(moved) == 1 else moved[0].fuse(moved[1:])
        piece = tool.cut(original) if adds else tool.common(original)
        piece_mm3, validate = abs(piece.Volume), True
    kept = original if adds else after
    if abs(piece_mm3 - change) > tolerance:
        # The result is not the body plus/minus the slabs: material went both ways (pavilion door jamb +437.2 mm,
        # Face1647: 10 faces merged). Splitting it exactly takes whole-body Booleans (one ran 236 s there and
        # still could not split it), so the preview shows the result itself, uncoloured: exact, no Boolean.
        return (('result', feature_name, after, after_mm3, False),)
    return (('original', reference_name, kept, before_mm3 if adds else after_mm3, False),
            ('added' if adds else 'removed', feature_name if adds else reference_name, piece, piece_mm3, validate))


_SUB_LINKS = ('App::PropertyLinkSub', 'App::PropertyLinkSubList')


def _name_elements(source, staged):
    """BUG-5226: give the copies the element names of their originals. copyObject leaves them out, so a feature on
    "Face6" of a body (a Thicken) took whatever face had that number once the previewed edit had renumbered them."""
    from ..cad.face_links import copied_tags  # noqa: PLC0415

    picks, bodies = [], {}
    for copy in staged.Objects:
        for name in getattr(copy, 'PropertiesList', ()):
            if copy.getTypeIdOfProperty(name) not in _SUB_LINKS or name == 'AttachmentSupport':
                continue
            value = getattr(copy, name)
            rows = value if isinstance(value, list) else [value] if value else []
            owners = [obj for obj, subs in rows if any(str(sub).startswith(('Face', 'Edge')) for sub in
                                                       (subs if isinstance(subs, (list, tuple)) else [subs]))]
            if owners:
                picks.append((copy, name, value))
                for owner in owners:
                    bodies.update({obj.Name: obj for obj in (owner, *owner.OutListRecursive)
                                   if obj.isDerivedFrom('Part::Feature') and 'Sketch' not in obj.TypeId})
    for name, copy in bodies.items():
        original = source.getObject(name)
        if original is not None and original.TypeId == copy.TypeId and original.Shape.ElementMapSize:
            copy.Shape = original.Shape
    for copy, name, value in picks:
        if 'ReadOnly' not in copy.getPropertyStatus(name):
            setattr(copy, name, value)  # read again, with the names
    if picks:
        copied_tags(source, staged)


def _untouch_copies(source, staged):
    """Leave each copy as touched as its original (BUG-2558).

    copyObject marks every copy touched, so the edit's first recompute in the clone rebuilt the whole copied
    model: 357 objects of the pavilion in 186 s, against 2 s for the same edit on the source, and to shapes
    that differ from the source's (a recompute is not a no-op on a model saved by another build). A copy carries
    its original's stored properties, Shape included, so an original that is up to date gives a copy that is
    up to date: the clone then recomputes what the edit touches, as the commit does on the source.
    """
    for copy in staged.Objects:
        original = source.getObject(copy.Name)
        if (original is not None and original.TypeId == copy.TypeId and 'Touched' not in original.State
                and 'Touched' in copy.State):
            copy.purgeTouched()


#: BUG-3504: context-manager factories entered around the copy of a preview clone. A document observer that never
#: acts on the hidden clone registers one that detaches it for the copy: each of the copy's ~8,000 property signals
#: (400 objects) is otherwise dispatched to it, and that dispatch alone, not its early return, cost ~115 ms a copy.
COPY_QUIET = []


@contextmanager
def quiet_copy():
    """Enter every `COPY_QUIET` factory (one that fails is skipped: a slower copy, never a failed one)."""
    entered = []
    try:
        for factory in list(COPY_QUIET):
            try:
                manager = factory()
                manager.__enter__()
            except Exception:  # noqa: BLE001
                continue
            entered.append(manager)
        yield
    finally:
        for manager in reversed(entered):
            try:
                manager.__exit__(None, None, None)
            except Exception:  # noqa: BLE001 - reattaching one observer must not stop the others
                pass


def settle_linked_documents(document) -> list:
    """BUG-4400: rebuild, outside any transaction, the part documents *document* links to that still wait for a
    rebuild (a part file opened with its features touched). The private copy links to the same part documents, so
    the preview's recompute rebuilt them inside its own transaction, and the commit on the copy left a
    "FoamCAD: Assembly Mate Create" undo step in the part document and in the assembly (whose joints followed the
    rebuilt part): one Mate showed two undo entries. Returns the names of the documents rebuilt."""
    import threading  # noqa: PLC0415

    dependents = getattr(document, "getDependentDocuments", None)
    if not callable(dependents) or threading.current_thread() is not threading.main_thread():
        return []
    rebuilt = []
    try:
        others = [d for d in dependents() if d.Name != document.Name]
    except Exception:  # noqa: BLE001 - no dependency list: the preview runs as before
        return []
    for other in others:
        try:
            if other.mustExecute():
                other.recompute()
                rebuilt.append(other.Name)
        except Exception:  # noqa: BLE001 - a part that fails its rebuild is reported by the preview itself
            pass
    return rebuilt


@contextmanager
def isolated_facade(facade, scope=None):
    """Yield a disposable native clone; callers must exclude external effects.

    ``scope`` (BUG-1651/1711): object names to copy instead of every object (the GUI's ``preview_scope``
    result: the named bodies, what touches them, what depends on them and their containers; copyObject
    brings their inputs). The clone then costs what the edit touches, not the whole model. A copy that
    renames an object cannot honour the request's names, so it is redone as a full copy.
    """
    import FoamApp

    from ..param.registry import registry_of
    from ..param.targets import follow_copies

    source = facade.document
    if source is None:
        raise ValueError('Preview needs an active document')
    active = FoamApp.ActiveDocument
    staged = None
    try:
        # FoamCAD coordinates transactions through ActiveDocument. Leaving the
        # source active would insert an empty undo entry there when the staged
        # Facade opens its transaction, so the staged copy must be active.
        # ISSUE-25 D-02: each activation signal updates every view and command
        # in the GUI. Clearing the active document first (no signal) makes the
        # temporary newDocument keep the copy active without re-activating the
        # source, and closing the active copy clears it without a signal, so
        # the restore below is the only activation.
        FoamApp.setActiveDocument('')
        staged = FoamApp.newDocument('FoamCADPreview', 'Preview', True, True)
        if getattr(FoamApp.ActiveDocument, 'Name', None) != staged.Name:
            FoamApp.setActiveDocument(staged.Name)
        if scope is not None:
            wanted = [source.getObject(name) for name in sorted(scope)]
            if None in wanted:
                scope = None
            else:
                with quiet_copy():
                    staged.copyObject(wanted, True)
                if not set(scope) <= {obj.Name for obj in staged.Objects}:
                    FoamApp.closeDocument(staged.Name)  # renamed on copy: the request would name the wrong objects
                    FoamApp.setActiveDocument('')
                    staged = FoamApp.newDocument('FoamCADPreview', 'Preview', True, True)
                    if getattr(FoamApp.ActiveDocument, 'Name', None) != staged.Name:
                        FoamApp.setActiveDocument(staged.Name)
                    scope = None
        with quiet_copy():
            if scope is None and source.Objects:
                staged.copyObject(list(source.Objects), True)
            _name_elements(source, staged)
            _untouch_copies(source, staged)
        # Hidden documents have no GUI view; operations still use their
        # normal native model handlers, links, constraints and recompute.
        clone = Facade(graph=deepcopy(facade._graph),
                       regions=deepcopy(facade._regions),
                       capabilities=facade._capabilities,
                       policy=facade._policy, document=staged)
        clone._handlers = dict(facade._handlers)
        from ..param.configs import follow_copy  # noqa: PLC0415

        registry = registry_of(clone._regions)
        follow_copy(registry, source, staged)
        if registry is not None and registry.targets:  # F-12-4: the copies stand for the bound objects
            follow_copies(registry, source, staged)
        yield clone
    finally:
        if staged is not None:
            FoamApp.closeDocument(staged.Name)
        if active is not None and active.Name in FoamApp.listDocuments():
            FoamApp.setActiveDocument(active.Name)


def _coordinate_system(obj) -> bool:
    """App::Origin or a datum coordinate system: the owner of generated axes, planes and an origin point."""
    if getattr(obj, 'TypeId', '') == 'App::Origin':
        return True
    derived = getattr(obj, 'isDerivedFrom', None)
    return bool(derived is not None and derived('App::LocalCoordinateSystem'))


def geometry_preview(facade, command, *, _snapshot_owned=False, scope=None):
    """Return exact shapes or governed plans without changing the source.

    The GUI's shared preview entry point calls this function for both kinds.
    Only the fixed isolated worker sets _snapshot_owned: its document already
    is a private immutable-input copy that is discarded when the child exits.
    Plan handlers run in DRY_RUN on the disposable facade, so validation,
    policy refusals and their own artifacts remain authoritative.
    """
    if command.command_id in PLAN_COMMANDS:
        with isolated_facade(facade) as clone:
            result = clone.execute(replace(command, mode=ExecutionMode.DRY_RUN))
            return replace(result, new_revision=None, journal_entry=None)
    # BUG-2768: Edit Dimension draws the sketch as the typed value solves it, from the private copy
    # PLAN-028 PS-1: a parameter slider tick regenerates the private copy (the registry rides along in `regions`)
    if command.command_id not in GEOMETRY_COMMANDS and command.command_id not in ('CAD.SKETCH.CONSTRAINT.SET', 'PARAM.REGENERATE'):
        return CommandResult(status=LifecycleState.CANCELLED,
                             command_id=command.command_id,
                             message='Preview is not available for this tool.')
    if command.command_id == 'CAD.ASSEMBLY.PLACE':
        moved = _placement_preview(facade, command, scope)
        if moved is not None:
            return moved
    from ..cad import group_input  # noqa: PLC0415
    from ..cad.thicken_finish import preview as no_finish  # noqa: PLC0415 - a preview skips the Shape.Volume refit (fix round 3)

    if not _snapshot_owned:
        settle_linked_documents(facade.document)  # BUG-4400: not inside the copy's transaction
    with (nullcontext(facade) if _snapshot_owned else isolated_facade(facade, scope)) as clone, no_finish():
        staged = clone.document
        pull_before, members = {}, {}
        if command.command_id in _PULL_COMMANDS:
            with suppress(GeometryError):  # said by the command itself
                command = group_input.members(staged, command)[0]  # the body the command will edit
            for key in ('base', 'target_body'):
                name = command.params.get(key)
                obj = staged.getObject(str(name)) if name else None
                if obj is not None and hasattr(obj, 'Shape') and not obj.Shape.isNull():
                    pull_before[obj.Name] = _world_shape(obj)
                    if key == 'base':
                        members = _group_shapes(obj)
        standing = _standing_shapes(staged)
        before = {obj.Name for obj in staged.Objects}
        hidden_before = {obj.Name for obj in staged.Objects if not getattr(obj, 'Visibility', True)}
        result = clone.execute(replace(command, mode=ExecutionMode.EXECUTE))
        if not result.succeeded and not result.needs_review:
            return replace(result, new_revision=None, journal_entry=None)
        # Handlers normally already recompute their affected dependency graph.
        # Avoid a second whole-document traversal when no dirty nodes remain.
        # When needed, native recompute preserves its dependency ordering.
        if staged.mustExecute():
            staged.recompute()
        artifacts = []
        from ..cad.display_cache import DisplayGeometryCache
        from ..direct.stack import known_volume  # noqa: PLC0415
        display_cache = DisplayGeometryCache()
        pull_related = set()
        pull_containers = set()
        resolution = (_pull_resolution(command, result)
                      if command.command_id in _PULL_COMMANDS else None)
        policy, resolved_target = resolution or (None, None)
        if resolution is not None:
            source_name = command.params.get('base')
            if source_name:
                pull_related.add(str(source_name))
            if policy in ('join', 'cut') and resolved_target:
                pull_related.add(str(resolved_target))
            pulls = _pull_results(result) or [(policy, resolved_target, (), None)]
            for one_policy, one, further, _feature in pulls:
                pull_related.update(further)
                if one_policy in ('join', 'cut') and one:
                    pull_related.add(one)
            pull_related.update(ref.identifier for ref in result.created)
            if policy == 'modify':
                pull_related.update(members)
            for name in tuple(pull_related):
                member = staged.getObject(name)
                getter = getattr(member, 'getParentGeoFeatureGroup', None)
                parent = getter() if getter is not None else None
                while parent is not None and parent.Name not in pull_containers:
                    pull_containers.add(parent.Name)
                    getter = getattr(parent, 'getParentGeoFeatureGroup', None)
                    parent = getter() if getter is not None else None
            try:
                pull_artifacts = []
                for one_policy, one, further, feature in pulls:
                    pull_artifacts += _pull_difference_artifacts(
                        staged, result, command, pull_before, display_cache, (one_policy, one), further, feature, members)
                for ref in result.created:  # BUG-5137: the areas not pulled stay on screen
                    rest = staged.getObject(ref.identifier)
                    if hasattr(rest, 'UsedAreas') and getattr(rest, 'Visibility', True):
                        pull_artifacts.append(_geometry_artifact(rest.Name, _world_shape(rest), display_cache,
                                                                 role='area', volume=0.0))
            except (ValueError, RuntimeError) as exc:
                return CommandResult(status=LifecycleState.CANCELLED,
                                     command_id=command.command_id,
                                     message=f'Pull preview refused: {exc}')
        else:
            pull_artifacts = []
        # BUG-4988: an App::Part (an assembly) is shown by its members. Drawn as one shape, all of it took the
        # preview's colour; member by member, what the command left alone keeps its own look.
        containers = pull_containers | {obj.Name for obj in staged.Objects if obj.isDerivedFrom('App::Part')}
        stale_pull_target = (
            str(command.params.get('target_body'))
            if resolution is not None
            and policy not in ('join', 'cut') and command.params.get('target_body')
            else None)
        # BUG-2768: a sketch in a Body is hidden while it is edited; its own Edit Dimension draws it all the same
        edited = command.params.get('sketch') if command.command_id == 'CAD.SKETCH.CONSTRAINT.SET' else None
        # The full resulting assembly makes removals and booleans visible,
        # including tools whose result modifies an existing object's shape.
        # BUG-5184: a zone split draws the zone and the fluid around it apart; alike, the fluid hid the zone
        zone_roles = {a.payload[side]['object']: role for a in result.artifacts if a.kind == 'zone_split'
                      for side, role in (('inside', 'zone'), ('outside', 'surround'))}
        for obj in staged.Objects:
            if obj.Name in pull_related or obj.Name in containers or hasattr(obj, group_input.HELPER):
                continue
            # BUG-5004: what is hidden stays hidden. M7 D-B043-6: so does a source the command hides (its result
            # replaces it)
            if obj.Name != edited and _out_of_sight(obj, before):
                continue
            # App::Origin owns generated X/Y/Z axes, planes and its origin
            # point.  They are coordinate-system furniture rather than model
            # output.  In particular App::Line represents an infinite line;
            # TopoShape.writeInventor cannot tessellate it and raises an
            # opaque C++ exception.  Keep ordinary sketches, datum features
            # and edge-only results eligible by testing ownership, not shape
            # dimension or TypeId alone.  BUG-4070: a datum coordinate system
            # (CAD.DATUM.CREATE kind lcs) owns the same furniture.
            if any(_coordinate_system(parent) for parent in getattr(obj, 'InList', ())):
                continue
            # A sketch's support link does not consume its supporting solid.
            # Hide inputs only when a downstream solid represents their result.
            # BUG-3936: a plain group (the Pattern / Symmetry relation group)
            # is not drawn below (no Placement), so it represents nothing.
            # BUG-4988, 4997: nor does a linked copy consume the body it shows again; a hidden source stays undrawn.
            # BUG-5004: nor does a result that is and stays hidden. BUG-5009, 5015: nor a body that only follows it.
            shown = getattr(obj, 'Visibility', True)
            if obj.Name != stale_pull_target and any(
                   parent.Name not in containers and hasattr(parent, 'Placement') and
                   not (shown and _linked_copy(parent)) and not _only_follows(parent, obj) and
                   not _only_reads(parent, obj) and
                   not (parent.Name in hidden_before and not getattr(parent, 'Visibility', True)) and
                   not _stood_beside(parent, obj, before, hidden_before) and
                   getattr(parent, 'Shape', None) is not None and (parent.Shape.Solids or _emptied(parent))
                   and not (getattr(parent, 'Source', None) is obj and
                            getattr(parent, 'TargetBody', None) is not obj and
                            'Sketch' not in obj.TypeId)
                   for parent in obj.InList):
                continue
            # BUG-731: a Mesh object (a wrap above the shell limit) has no Shape; draw its facets.
            if obj.isDerivedFrom('Mesh::Feature') and getattr(obj, 'Mesh', None) is not None:
                artifact = _mesh_artifact(obj)
                if artifact is not None:
                    artifacts.append(artifact)
                continue
            shape = getattr(obj, 'Shape', None)
            # BUG-5166: a Part datum plane's shape is the unbounded plane, which draws nothing; draw the rectangle
            # its view provider shows (`DisplayExtents`)
            plane = obj.TypeId == 'Part::DatumPlane' and bool(getattr(obj, 'DisplayExtents', None))
            if plane:
                shape = _plane_rectangle(obj)
            # A plain group (e.g. Part_ExplodeCompound's GrExplode) reports its
            # members' shape but has no Placement; the members draw themselves.
            if shape is None or shape.isNull() or not hasattr(obj, 'Placement'):
                continue
            # A datum axis's shape cannot be written to Inventor (upstream 1.1
            # raises "Unknown C++ exception"); its view provider draws it.
            if obj.TypeId in ('Part::DatumLine', 'PartDesign::Line'):
                continue
            if _untouched(obj, shape, standing):
                artifacts.append(_unchanged_artifact(obj.Name, None))
                continue
            artifacts.append(_geometry_artifact(obj.Name, shape if plane else _world_shape(obj), display_cache,
                                                role=zone_roles.get(obj.Name), volume=known_volume(shape)))
        artifacts.extend(pull_artifacts)
        visible = bool(artifacts)
        if artifacts:
            artifacts[0].payload['performance'] = display_cache.metrics()
        # Handler reports a panel reads while previewing (Thicken's flipped_faces)
        # follow the geometry.
        artifacts.extend(a for a in result.artifacts if a.kind in _PANEL_REPORTS)
        return CommandResult(status=LifecycleState.PLANNED,
                             command_id=command.command_id,
                             artifacts=artifacts, warnings=result.warnings,
                             message='Preview — model unchanged' if visible else
                                     'No visible geometry was produced by this preview.')


#: BUG-2587: (own-frame shape, geometry_key, inventor, |volume|) of the last bodies a placement preview drew. A
#: pure move keeps the TShape, so every later pose of the same body reuses them. Bounded (each holds one body's
#: Inventor text); an entry only ever answers for the very same TShape, so a stale one can never be drawn.
PLACED_LIMIT = 4
_PLACED: list = []


def _rigid_body(target):
    """`target` is a body that CAD.ASSEMBLY.PLACE only relocates: a Part feature that nothing contains or uses, not
    attached, its Placement not driven by an expression, and its shape sitting at its Placement. Anything else
    (assembly members, App::Part, links, inputs of other features) takes the full preview."""
    try:
        if target is None or not target.isDerivedFrom('Part::Feature') or target.InList:
            return False
        from ..direct.stack import follows_base  # noqa: PLC0415

        if str(getattr(target, 'MapMode', 'Deactivated')) != 'Deactivated' or follows_base(target):
            return False  # F-2-1: the result of a direct edit is moved with the body it was made on
        if any(str(path).lstrip('.').startswith('Placement') for path, _expr in target.ExpressionEngine):
            return False
        shape = target.Shape
        if shape.isNull():
            return False
        have, want = shape.Placement.toMatrix().A, target.Placement.toMatrix().A
        return all(abs(a - b) <= 1e-9 for a, b in zip(have, want))
    except Exception:  # noqa: BLE001 - anything unusual takes the full preview
        return False


def _placed_display(target, own):
    """`(geometry_key, inventor, |volume|)` of `target`'s shape `own` in its own frame; tessellated once per TShape,
    and measured only when no commit or edit of this process measured it already (`shape_memo`)."""
    import hashlib

    from ..cad import shape_memo
    from ..cad.display_cache import display_deviation

    for index, (known, key, inventor, volume) in enumerate(_PLACED):
        try:
            same = known.isPartner(own) and known.Orientation == own.Orientation
        except Exception:  # noqa: BLE001
            same = False
        if same:
            _PLACED.insert(0, _PLACED.pop(index))
            return key, inventor, volume
    local = own.cleaned()  # tessellate a copy: the document's shape keeps its own triangulation
    box = local.BoundBox
    inventor = local.writeInventor(Deviation=display_deviation(box.DiagonalLength if box.isValid() else None))
    key = hashlib.sha256(inventor.encode('utf-8')).hexdigest()
    signed = shape_memo.recall_volume(own)
    if signed is None:  # the commit that put the body where it is signed its own-frame volume (geometry_signature)
        recalled = shape_memo.recall(target.Document, target.Shape)
        signed = recalled[1] if recalled is not None else None
    if signed is None:
        signed = own.Volume
        shape_memo.remember_volume(own, signed)
    _PLACED.insert(0, (own, key, inventor, abs(signed)))
    del _PLACED[PLACED_LIMIT:]
    return key, inventor, abs(signed)


def _placement_preview(facade, command, scope):
    """BUG-2587: the CAD.ASSEMBLY.PLACE preview of a rigid body, without the isolated clone and execute (4.1 s on
    the pavilion: copyObject 1.1 s, Volume 1.6 s, BRep hash and Inventor 1.0 s).

    A placement changes a body's Location only, so the preview is the body's own unchanged geometry drawn at
    the pose the commit will set: `place_pose` is the handler's own pose computation. None when the request
    is not that simple or anything fails; the full preview then gives the authoritative answer or refusal.
    """
    from ..cad.features import place_pose
    from ..cad import shape_memo
    from . import params as params_contract

    document = facade.document
    params = dict(command.params or {})
    try:
        facade._graph.check_expected(command.expected_revision)
        params_contract.check(command.command_id, params)
        target = document.getObject(str(params['target'])) if document is not None else None
        if not _rigid_body(target) or not getattr(target, 'Visibility', True):
            return None

        def lookup(name):
            obj = document.getObject(name)
            if obj is None:
                raise ValueError(name)
            return obj

        placement = place_pose(target, params, lookup)
        own = shape_memo.in_own_frame(target.Shape)
        if not shape_memo.at_identity(own):
            return None
        key, inventor, volume = _placed_display(target, own)
    except Exception:  # noqa: BLE001 - refusals are the full path's to give
        return None
    payload = {
        'object': target.Name, 'inventor': inventor, 'geometry_key': key,
        'placement': {'position': list(placement.Base), 'rotation': list(placement.Rotation.Q)},
        'volume': volume,
        'performance': {'shared_instance_hits': 0, 'unique_geometry': 1, 'serialized_bytes': len(inventor),
                        'hash_ms': 0.0, 'serialize_ms': 0.0, 'placement_only': True},
    }
    artifacts = [OperationArtifact(kind='geometry-preview', payload=payload)]
    # The display hides every object of the scope (the whole document without one) that has no artifact: the
    # other bodies did not change, so their own views stay on screen
    others = sorted(scope) if scope is not None else [obj.Name for obj in document.Objects]
    artifacts.extend(_unchanged_artifact(name, None) for name in others if name != target.Name)
    return CommandResult(status=LifecycleState.PLANNED, command_id=command.command_id,
                         artifacts=artifacts, message='Preview — model unchanged')


# SM-50: sketch edits are in-document and side-effect free, and they are what
# an agent most often wants to try before committing a surface change.
METRIC_COMMANDS = GEOMETRY_COMMANDS | frozenset({
    'CAD.SKETCH.CREATE', 'CAD.SKETCH.GEOMETRY.CREATE', 'CAD.SKETCH.GEOMETRY.REPLACE',
    'CAD.SKETCH.GEOMETRY.DELETE', 'CAD.SKETCH.CONSTRAINT.ADD',
    'CAD.SKETCH.CONSTRAINT.REMOVE', 'CAD.SKETCH.FILLET',
    'CAD.SKETCH.TRIM', 'CAD.SKETCH.EXTEND', 'CAD.SKETCH.MIRROR', 'CAD.SKETCH.OFFSET',
    'CAD.SKETCH.CHAMFER', 'CAD.SKETCH.CORNER_TRIM', 'CAD.SKETCH.CONVERT', 'CAD.SKETCH.CONSTRAINT.SET',
    'CAD.SKETCH.STATUS', 'CAD.SKETCH.MOVE', 'CAD.SKETCH.ROTATE',
    'CAD.SKETCH.SCALE', 'CAD.SKETCH.PATTERN.LINEAR', 'CAD.SKETCH.PATTERN.CIRCULAR', 'CAD.SKETCH.TEXT',
    'CAD.SKETCH.RECTANGLE',
    # BUG-1883/1884: the association change of a Replace or a Reimport is read on the clone before commit.
    'CAD.ASSEMBLY.REPLACE', 'DOC.REIMPORT.STEP', 'DOC.REIMPORT.DXF',
})


def _box(box):
    return [round(v, 6) for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)]


def _object_metrics(obj, unchanged_from=None):
    """Validity, tight and loose bounds, volume and area of one staged object.

    A shape the edit already validated or measured in this process keeps that answer.
    *unchanged_from*: the object's pre-edit shape, when it is unchanged in the clone (BUG-2403, lead grant).
    It is not validated or measured again: validity and volume are what the edit itself recorded for that
    shape (None when it recorded none); area and tight bounds are not re-measured (None).
    """
    entry = {'object': obj.Name, 'label': obj.Label, 'type': obj.TypeId,
             'state': list(getattr(obj, 'State', ()))}
    shape = getattr(obj, 'Shape', None)
    if shape is None or shape.isNull():
        entry['shape'] = None
        return entry
    from ..direct import stack  # noqa: PLC0415 - the edit's own validity and volume memos
    if unchanged_from is not None:
        known = (shape, unchanged_from)
        volume = next((v for v in map(stack.known_volume, known) if v is not None), None)
        entry.update(unchanged=True, valid=True if any(map(stack.known_valid, known)) else None,
                     solids=len(shape.Solids), shells=len(shape.Shells), faces=len(shape.Faces),
                     edges=len(shape.Edges), bounds_loose=_box(shape.BoundBox), area=None,
                     volume=volume if shape.Solids else None, bounds_tight=None)
        return entry
    # a changed shape the edit itself already validated or measured in this process is not checked again (the
    # same shape, so the same answer; BUG-2403: 7 s of isValid and Volume on the floor's 2327 faces)
    volume = stack.known_volume(shape) if shape.Solids else None
    entry.update(valid=True if stack.known_valid(shape) else valid_in_own_frame(shape), solids=len(shape.Solids),
                 shells=len(shape.Shells), faces=len(shape.Faces), edges=len(shape.Edges),
                 bounds_loose=_box(shape.BoundBox),
                 area=shape.Area if shape.Faces else 0.0,
                 volume=(volume if volume is not None else abs(shape.Volume)) if shape.Solids else None)
    try:
        entry['bounds_tight'] = _box(shape.optimalBoundingBox(False, False))
    except Exception as exc:  # noqa: BLE001 - a null or degenerate shape
        entry['bounds_tight'] = None
        entry['bounds_tight_error'] = str(exc)
    return entry


PREVIEW_DEVIATION_SAMPLES = 6  # per face per side; a preview reading, not the SM-33 report


def _input_object(source, command, obj, change):
    """The source object a staged result is measured against, or None.

    A modified object against its own pre-edit state; a created one against
    the single object its ``target`` or ``base`` parameter names.
    """
    if change == 'modified':
        return source.getObject(obj.Name)
    ref = command.params.get('target', command.params.get('base'))
    if not isinstance(ref, str):
        return None
    found = source.getObject(ref.partition('.')[0])
    return found if found is not None and found.Name != obj.Name else None


#: BUG-2403: grid cells sampled per side at most. A bigger change is sampled sparser and the reading says
#: "capped"; without it a 2300-face floor took over 20 minutes of distToShape calls in one preview.
PREVIEW_DEVIATION_MAX_POINTS = 400
#: a reading over that budget is a sparse lower bound anyway, so it gets this smaller one (lead decision, round E)
PREVIEW_DEVIATION_CAPPED_POINTS = 100


#: rounding (mm) of the face bounds that bucket twin candidates; a value on a rounding edge only makes a face
#: count as changed (sampled), never the reverse
_TWIN_DIGITS = 4


def _signature(face):
    """What a face rebuilt without change keeps (BUG-2423; a Pull keeps no TShapes): its surface type, edge
    count, rounded vertex points, each edge's curve type and middle point and, for a plane, its normal and
    offset. Area is left out on purpose: its
    integration cost about 2 ms a face, 9 s on the 2300-face floor."""
    surface = face.Surface
    plane = None
    if surface.TypeId == 'Part::GeomPlane':
        n, p = surface.Axis, surface.Position
        if face.Orientation == 'Reversed':
            n = n * -1.0
        plane = (tuple(round(v, 9) for v in (n.x, n.y, n.z)), round(n.x * p.x + n.y * p.y + n.z * p.z, _TWIN_DIGITS))
    points = tuple(sorted(tuple(round(c, _TWIN_DIGITS) for c in (v.Point.x, v.Point.y, v.Point.z))
                          for v in face.Vertexes))
    edges = tuple(sorted(_edge_signature(edge) for edge in face.Edges))
    return surface.TypeId, len(face.Edges), points, plane, edges


def _edge_signature(edge):
    """(curve type, rounded point at the parameter middle): tells a straight edge from an arc between the same
    vertices (round E)."""
    try:
        mid = edge.valueAt(0.5 * (edge.FirstParameter + edge.LastParameter))
        return edge.Curve.TypeId, tuple(round(c, _TWIN_DIGITS) for c in (mid.x, mid.y, mid.z))
    except Exception:  # noqa: BLE001 - a degenerated edge has no curve
        return 'degenerated', ()


def _bounds_key(face):
    b = face.BoundBox
    return tuple(round(v, _TWIN_DIGITS) for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax))


def _face_changes(shape, other):
    """(0-based changed faces of *shape*, of *other*): faces with no unchanged twin on the other side
    (BUG-2403, BUG-2423).

    Candidates are looked up by rounded bounds (a hash, not a pairwise search). A twin shares the TShape
    (isPartner) or, failing that, the `_signature`; each signature is computed once, and only for a face that
    has candidates. A face carried through untouched is skipped (its deviation is 0); a moved or reshaped one
    is not.
    """
    mine, theirs = shape.Faces, other.Faces
    buckets = {}
    for j, face in enumerate(theirs):
        buckets.setdefault(_bounds_key(face), []).append(j)
    signatures = {}

    def signature(side, index, face):
        if (side, index) not in signatures:
            signatures[side, index] = _signature(face)
        return signatures[side, index]

    changed, twinned = [], set()
    for i, face in enumerate(mine):
        candidates = buckets.get(_bounds_key(face), ())
        twin = next((j for j in candidates if face.isPartner(theirs[j])), None)
        if twin is None:
            twin = next((j for j in candidates if signature(0, i, face) == signature(1, j, theirs[j])), None)
        if twin is None:
            changed.append(i)
        else:
            twinned.add(twin)
    return changed, [j for j in range(len(theirs)) if j not in twinned]


def _changed_faces(shape, other):
    """0-based indices of *shape*'s faces with no unchanged twin in *other* (see `_face_changes`)."""
    return _face_changes(shape, other)[0]


def _deviation(staged_obj, input_obj, ref=None):
    """SM-50: bidirectional sampled deviation of the staged result from its input.

    *ref* is the clone's own copy of the input shape (BUG-2403): it shares TShapes with the result, so only
    the faces the operation changed are sampled. Without it the source object's shape is used.
    """
    from ..cad import surface_analysis  # noqa: PLC0415 - facade is kernel-free

    shape = getattr(staged_obj, 'Shape', None)
    ref = getattr(input_obj, 'Shape', None) if ref is None else ref
    if shape is None or ref is None or shape.isNull() or ref.isNull() or not shape.Faces or not ref.Faces:
        return None
    try:
        target_faces, reference_faces = _face_changes(shape, ref)
        if not target_faces and not reference_faces:
            return {'against': input_obj.Name, 'max_mm': 0.0, 'evidence': 'unchanged', 'samples': 0,
                    'lower_bound': False, 'capped': False, 'coverage': {'target_faces': len(shape.Faces), 'changed_target_faces': 0,
                                 'changed_reference_faces': 0, 'capped': False}}
        cells = PREVIEW_DEVIATION_SAMPLES ** 2 * max(len(target_faces), len(reference_faces))
        # over the budget: a sparse lower bound, made cheaply
        budget = (PREVIEW_DEVIATION_MAX_POINTS if cells <= PREVIEW_DEVIATION_MAX_POINTS
                  else PREVIEW_DEVIATION_CAPPED_POINTS)
        report = surface_analysis.deviation(shape, ('shape', ref), samples=PREVIEW_DEVIATION_SAMPLES,
                                            worst=1, tolerance=None, max_points=budget,
                                            target_faces=target_faces, reference_faces=reference_faces)
    except Exception as exc:  # noqa: BLE001 - a metric must not fail the preview
        return {'against': input_obj.Name, 'error': str(exc)}
    coverage = report['coverage']
    capped = coverage['capped']
    stated = {'target_faces': coverage['target_faces'], 'changed_target_faces': len(target_faces),
              'changed_reference_faces': len(reference_faces), 'capped': capped}
    if capped:
        stated['cap'] = coverage['cap']
    # BUG-2423 honesty: only changed faces are sampled, so a capped reading is a lower bound ("sparse"), and
    # nothing sampled is "not measured" (None), never a 0.0
    max_mm, evidence = report['max_mm'], report['evidence']
    if max_mm is None:
        evidence = 'not measured (capped)' if capped else 'not measured'
    elif capped:
        evidence = 'sparse'
    return {'against': input_obj.Name, 'max_mm': max_mm, 'evidence': evidence,
            'lower_bound': bool(capped and max_mm is not None),
            'samples': coverage['target_samples'], 'capped': capped, 'coverage': stated,
            'worst': {k: v['worst'][0] for k, v in report['directions'].items() if v.get('worst')}}


_CONTINUITY_KEYS = ('achieved', 'max_gap_mm', 'max_angle_deg', 'g2_ratio_to_allowed', 'stations')


def _continuity(node, requested=None, path='', out=None):
    """SM-50: every requested/achieved seam reading the handler reported, flattened."""
    out = [] if out is None else out
    if isinstance(node, dict):
        if isinstance(node.get('continuity'), str):
            requested = node['continuity']
        if 'achieved' in node or (requested and 'max_gap_mm' in node):
            out.append(dict({'at': path or '.', 'requested': requested},
                            **{k: node[k] for k in _CONTINUITY_KEYS if k in node}))
            return out
        for key, value in node.items():
            _continuity(value, requested, f'{path}.{key}' if path else key, out)
    elif isinstance(node, (list, tuple)):
        for index, value in enumerate(node):
            _continuity(value, requested, f'{path}[{index}]', out)
    return out


#: BUG-1483: the GUI registers `Gui.preview_jobs.preview_scope` here (the kernel cannot import Gui). With it a
#: PREVIEW_ONLY measurement clones the objects the edit touches, not the whole model (an airliner clone is ~75 s).
SCOPE_PROVIDER = None


def _metrics_scope(facade, command):
    provider = SCOPE_PROVIDER
    document = facade.document
    if provider is None or document is None or command.command_id == 'CAD.BATCH':
        return None
    try:
        scope = provider(document, command.command_id, dict(command.params or {}))
    except Exception:  # noqa: BLE001 - any doubt means the whole-document clone
        return None
    return scope or None


def _heal_before(document, command, before):
    """BUG-2558: the edit heals the bodies it names first (`Facade._heal_inherited`: `tolerance_health.repair`), and
    that heal really changes faces (a stray vertex removed). So ``before`` holds each such body as healed -- repair
    is memoised, the edit's own call is a memo hit -- and the heal is reported apart from the edit's deviation:
    {name: {"healed": ..., "reclosed": ...}} for every body the heal changed."""
    command_id = command.command_id
    if not command_id.startswith(Facade.HEAL_PREFIXES) or command_id in Facade.HEAL_EXEMPT:
        return {}
    from ..cad.tolerance_health import repair  # noqa: PLC0415

    names = []

    def collect(value):  # the same operand rule as `_heal_inherited`
        if isinstance(value, str):
            if value and value not in names and document.getObject(value) is not None:
                names.append(value)
        elif isinstance(value, dict):
            for item in value.values():
                collect(item)
        elif isinstance(value, (list, tuple, set)):
            for item in value:
                collect(item)

    collect(command.params)
    heals = {}
    for name in names:
        obj = document.getObject(name)
        shape = before.get(name)
        if shape is None or getattr(obj, 'TypeId', '') != 'Part::Feature' or not hasattr(shape, 'getTolerance'):
            continue
        try:
            fixed, heal, again = repair(shape)
        except Exception:  # noqa: BLE001 - a metric must not fail the preview; the edit's own heal still runs
            continue
        if heal is None and again is None:
            continue
        before[name] = fixed
        heals[name] = {
            'healed': None if heal is None else {
                k: heal[k] for k in ('max_tolerance_before_mm', 'max_tolerance_after_mm', 'volume_change')
                if k in heal} | {'vertices_moved': len(heal.get('vertices_moved', ()))},
            'reclosed': None if again is None else {
                k: again[k] for k in ('faces_reclosed', 'volume_change') if k in again}}
    return heals


def _measure_on_clone(facade, command, scope):
    with isolated_facade(facade, scope) as clone:
        staged = clone.document
        before = {}  # BUG-2403: the clone's own pre-edit shapes, which a modified result shares TShapes with
        for obj in staged.Objects:
            try:
                before[obj.Name] = obj.Shape
            except Exception:  # noqa: BLE001 - not a shape object
                pass
        heals = _heal_before(staged, command, before)
        result = clone.execute(replace(command, mode=ExecutionMode.EXECUTE))
        objects = []
        if result.succeeded or result.needs_review:
            for kind, refs in (('created', result.created), ('modified', result.modified)):
                for ref in refs:
                    obj = staged.getObject(ref.identifier) if ref.kind == 'object' else None
                    if obj is not None:
                        source = _input_object(facade.document, command, obj, kind)
                        deviation = None
                        if source is not None:  # a created result against the input as the clone recomputed it
                            mine = staged.getObject(source.Name) if kind == 'created' else None
                            ref = getattr(mine, 'Shape', None) if mine is not None else before.get(source.Name)
                            deviation = _deviation(obj, source, ref)
                        # unchanged: the same TShape as before the edit, or every face a twin of its old self
                        old = before.get(obj.Name)
                        same = old is not None and not old.isNull() and (
                            old.isPartner(obj.Shape) or (kind == 'modified' and deviation is not None
                                                         and deviation.get('evidence') == 'unchanged'))
                        entry = dict(_object_metrics(obj, unchanged_from=old if same else None), change=kind)
                        if deviation is not None:
                            entry['deviation'] = deviation
                        if obj.Name in heals:  # BUG-2558: the inherited-damage heal, apart from the edit's deviation
                            entry['heal'] = heals[obj.Name]
                        objects.append(entry)
    return result, objects


def preview_metrics(facade, command):
    """Run ``command`` on a disposable clone and measure what it would make.

    The source document, revision graph, undo stack and selection are never
    touched. The result is CANCELLED (nothing was committed) and carries a
    ``preview_metrics`` artifact; ``parent_revision`` is the head the preview
    was measured against, so committing with it as ``expected_revision``
    refuses if the model changed in between.
    """
    from time import perf_counter

    start = perf_counter()
    parent = facade._graph.head
    scope = _metrics_scope(facade, command)
    for attempt in (scope, None):
        result, objects = _measure_on_clone(facade, command, attempt)
        if attempt is None or result.succeeded or result.needs_review:
            break  # a failed scoped copy may lack something the command needs: measure on the whole model
    continuity = []
    for artifact in result.artifacts:
        _continuity(artifact.payload, path=artifact.kind, out=continuity)
    payload = {
        'parent_revision': str(parent) if parent else None,
        'would_succeed': result.succeeded,
        'status': result.status.value,
        'message': result.message,
        'objects': objects,
        'continuity': continuity,
        'preview_s': round(perf_counter() - start, 6),
        'timings': dict(result.timings),
    }
    return CommandResult(
        status=LifecycleState.CANCELLED,
        command_id=command.command_id,
        warnings=list(result.warnings),
        findings=list(result.findings),
        artifacts=[OperationArtifact(kind='preview_metrics', payload=payload)] + list(result.artifacts),
        message=('preview_only: no mutation performed; the command would '
                 + ('succeed' if result.succeeded else f'fail: {result.message}')),
    )
