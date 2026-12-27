# SPDX-License-Identifier: LGPL-2.1-or-later
"""Transient viewport overlay for isolated native geometry previews."""
from .stall_monitor import stage as _stage
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

_OVERLAY = [None]

# Only planar Pull artifacts carry these roles. Other previews retain the
# established uniform cyan material.
_PULL_MATERIALS = {
    'original': ((0.67, 0.70, 0.73), 0.06),
    'added': ((0.10, 0.82, 1.0), 0.16),
    'removed': ((1.0, 0.35, 0.20), 0.30),
    # BUG-5184: Rotating / Porous Region: the zone inside a see-through surrounding fluid
    'zone': ((1.0, 0.62, 0.10), 0.20),
    'surround': ((0.15, 0.8, 1.0), 0.80),
    'area': ((0.61, 0.64, 0.67), 0.0),  # BUG-5137: the areas of the sketch that are not pulled
}
_DEFAULT_MATERIAL = ((0.15, 0.8, 1.0), 0.25)


def _selection_snapshot(selection):
    """Keep names, rather than wrappers that a private document may invalidate."""
    return tuple(
        (
            str(getattr(entry, 'DocumentName', '')),
            str(getattr(entry, 'ObjectName', '') or
                getattr(getattr(entry, 'Object', None), 'Name', '')),
            tuple(str(name) for name in
                  (getattr(entry, 'SubElementNames', ()) or ())),
            _picked_points(entry, selection),
        )
        for entry in selection.getSelectionEx()
    )


def _picked_points(entry, selection=None):
    """One (x, y, z) per sub-element, so a restore keeps where the user clicked.

    A whole-body entry (a triple click) keeps its click point only in the
    complete selection; getSelectionEx drops it (ISSUE-26).
    """
    names = getattr(entry, 'SubElementNames', ()) or ()
    points = getattr(entry, 'PickedPoints', ()) or ()
    if not names and not points and selection is not None:
        points = _whole_body_pick(entry, selection)
    elif len(points) != len(names):
        return ()
    return tuple((float(p.x), float(p.y), float(p.z)) for p in points)


def _whole_body_pick(entry, selection):
    """The stored click point of a whole-body entry; (0, 0, 0) means none."""
    try:
        complete = selection.getCompleteSelection()
    except Exception:  # noqa: BLE001 - no complete selection: no pick
        return ()
    for item in complete or ():
        if ((getattr(item, 'DocumentName', None), getattr(item, 'ObjectName', None))
                != (getattr(entry, 'DocumentName', None), getattr(entry, 'ObjectName', None))
                or any(getattr(item, 'SubElementNames', ()) or ())):
            continue
        return [p for p in (getattr(item, 'PickedPoints', ()) or ())
                if p.x != 0 or p.y != 0 or p.z != 0][:1]
    return ()


def _restore_private_preview_selection(document, selection, before):
    """Undo selection loss from activating and closing the preview document.

    The native clone may clear the GUI selection while its document becomes
    active. Restore only an entirely cleared selection for the still-active
    source document; an intervening selection change belongs to the user.
    """
    import FoamApp

    if (not before or FoamApp.ActiveDocument is not document
            or _selection_snapshot(selection)):
        return
    if any(doc_name != document.Name or not document.getObject(object_name)
           for doc_name, object_name, *_ in before):
        return
    for doc_name, object_name, sub_names, *picks in before:
        points = picks[0] if picks else ()
        if sub_names:
            for index, sub_name in enumerate(sub_names):
                if points:  # the pick point, else PickedPoints read (0, 0, 0)
                    selection.addSelection(doc_name, object_name, sub_name, *points[index])
                else:
                    selection.addSelection(doc_name, object_name, sub_name)
        elif points:  # a triple-clicked body keeps its click point
            selection.addSelection(doc_name, object_name, '', *points[0])
        else:
            selection.addSelection(doc_name, object_name)


def scene_root(FoamGui):
    """The active document's 3D scene root (BUG-4104): a Drawing page can be the current view of the same
    document, and a page has no scene graph, so its document's 3D view takes the preview."""
    gui_doc = FoamGui.activeDocument()
    view = gui_doc.activeView()
    if view is None or not hasattr(view, "getSceneGraph"):
        views = getattr(gui_doc, "mdiViewsOfType", lambda _kind: [])("Gui::View3DInventor")
        view = next((v for v in views if v is not None and hasattr(v, "getSceneGraph")), None)
    if view is None:
        raise RuntimeError(tr("the document has no 3D view"))
    return view.getSceneGraph()


def clear():
    supersede_lane()  # PLAN-019 P5: Esc, Enter and a tool change drop previews still in flight
    _remove_overlay()


def _remove_overlay():
    from .preview_jobs import cancel
    cancel()
    previous, _OVERLAY[0] = _OVERLAY[0], None
    if previous is not None:
        _take_down(previous)


def _take_down(previous):
    root, node, switches = previous[:3]
    try:
        if root is not None and node is not None:
            root.removeChild(node)
    except Exception:
        pass  # The document/view may already have closed.
    for switch, value in switches:
        try:
            switch.whichChild = value
        except Exception:
            pass
    for parent, style in (previous[3] if len(previous) > 3 else ()):
        try:
            parent.removeChild(style)
        except Exception:
            pass


#: BUG-5132: what was on the screen when Done was pressed, until the result is drawn: {overlay, before, nodes}
_HELD = [None]
_HOLD_AT_MOST_S = 10.0  # a mesh that never comes must not leave the old picture behind for good


def hold_picture(document):
    """BUG-5132: Done was pressed. The preview and the bodies beside it stay on the screen until
    `settle_picture`; the view was empty from the end of the command until the new mesh had been built.

    A preview that hid something with its switch is not held: a snapshot would save that as hidden."""
    drop_held()
    overlay = _OVERLAY[0]
    if overlay is not None and overlay[2]:
        overlay = None  # `clear` takes it down
    elif overlay is not None:
        _OVERLAY[0] = None
    covered = [parent for parent, _style in overlay[3]] if overlay is not None else []
    before = []
    for obj in getattr(document, 'Objects', ()):
        view = getattr(obj, 'ViewObject', None)
        if not hasattr(obj, 'Shape') or not getattr(view, 'Visibility', False):
            continue
        switch = getattr(view, 'SwitchNode', None)
        root = getattr(view, 'RootNode', None)
        if switch is None or root is None or switch.whichChild.getValue() < 0 or root in covered:
            continue
        before.append((obj.Name, root, switch, switch.whichChild.getValue()))
    _HELD[0] = {'overlay': overlay, 'before': before, 'nodes': []}


def drop_held():
    """Take the held picture away: the model's own views show again."""
    held, _HELD[0] = _HELD[0], None
    if held is None:
        return
    if held['overlay'] is not None:
        _take_down(held['overlay'])
    for root, node in held['nodes']:
        try:
            root.removeChild(node)
        except Exception:  # noqa: BLE001 - the view may already have closed
            pass


def settle_picture(document, applied):
    """The command of `hold_picture` has ended. Refused: the model shows again at once. Applied: the old picture
    stays until the meshes of the result, built in the background, are drawn."""
    import time
    held = _HELD[0]
    if held is None:
        return
    try:
        waiting = [obj.ViewObject for obj in document.Objects
                   if getattr(getattr(obj, 'ViewObject', None), 'MeshStale', False)
                   and obj.ViewObject.Visibility] if applied else []
        if waiting:
            _draw_replaced(document, held)
    except Exception:  # noqa: BLE001 - a document closed meanwhile has nothing to hold
        waiting = []
    if not waiting:
        drop_held()
        return
    from PySide import QtCore
    until = time.monotonic() + _HOLD_AT_MOST_S

    def look():
        if _HELD[0] is not held:
            return  # the next Done or preview took it away
        try:
            busy = any(view.MeshStale and view.Visibility for view in waiting)
        except Exception:  # noqa: BLE001 - deleted meanwhile
            busy = False
        if busy and time.monotonic() < until:
            QtCore.QTimer.singleShot(10, look)
        else:
            drop_held()
    QtCore.QTimer.singleShot(0, look)


def _draw_replaced(document, held):
    """Draw the bodies the command has hidden or removed once more, from their own nodes."""
    import FoamGui
    from pivy import coin
    for name, root, switch, which in held['before']:
        obj = document.getObject(name)
        if obj is not None and obj.ViewObject.Visibility:
            continue
        node = coin.SoSeparator()
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        pick.setOverride(True)
        node.addChild(pick)
        # hidden: beside its own switch, where its place and its light are; removed: its whole root
        node.addChild(switch.getChild(which) if obj is not None else root)
        parent = root if obj is not None else scene_root(FoamGui)
        parent.addChild(node)
        held['nodes'].append((parent, node))


def _shows_body(obj, unchanged) -> bool:
    """PLAN-037: whether `obj` is a feature of a PartDesign Body the preview leaves as it is (`unchanged`: names)."""
    owner = getattr(obj, 'getParentGeoFeatureGroup', lambda: None)()
    return owner is not None and owner.TypeId == 'PartDesign::Body' and owner.Name in unchanged


def _keeps_members(obj, keep) -> bool:
    """BUG-4277: whether `obj` is a group (PartDesign Body, App::Part) holding a member the preview keeps on screen
    or draws itself (`keep`: names). A group draws its members' views under its own root, so hiding it hides them
    all. A Pull preview draws no container (the pulled feature is 'unchanged' when the pull adds), so the hidden
    Body took the pulled part and its neighbours with it and only the added slab stayed on screen. Such a group
    stays shown; a member the overlay redraws is hidden on its own. A group consumed whole (a Combine of two
    Bodies) holds no such member and is hidden as before."""
    has = getattr(obj, 'hasExtension', None)
    try:
        if has is None or not has('App::GroupExtension'):
            return False
    except Exception:  # noqa: BLE001 - an object that cannot answer is hidden as before
        return False
    seen, members = set(), list(getattr(obj, 'Group', None) or ())
    while members:
        member = members.pop()
        name = getattr(member, 'Name', None)
        if name in seen:
            continue
        seen.add(name)
        if name in keep:
            return True
        members.extend(getattr(member, 'Group', None) or ())
    return False


def _hide_pickable(view, coin):
    """Hide a covered body without making it unpickable (PLAN-021 A1-06).

    An override ``INVISIBLE`` draw style first in the body's root: Coin skips drawing it, but a ray pick still
    reaches it, so a click on a face under the preview selects that face of the real body. Returns
    ``(parent, style)`` for ``_remove_overlay``, or None when the view provider has no root to hold it.
    """
    root = getattr(view, 'RootNode', None)
    if root is None:
        return None
    style = coin.SoDrawStyle()
    style.style = coin.SoDrawStyle.INVISIBLE
    style.setOverride(True)
    root.insertChild(style, 0)
    return (root, style)


#: The open tool's "preview again" request, set by the options panel (BUG-332).
_RESTORE = [None]


def set_restore(callback):
    _RESTORE[0] = callback


def clear_for_save():
    """Hide the preview while a document is serialized, then ask the open tool for it again.

    A save (the 5-minute recovery checkpoint is one) must not write the overlay's hidden
    objects into the file, so the overlay goes and the background job is cancelled. Nothing
    asked for a new preview afterwards: the overlay stayed gone and a finished child result
    was dropped (BUG-332). The request runs once the save has returned.
    """
    from .preview_jobs import busy
    if not save_must_clear(_OVERLAY[0]):
        return
    wanted = _OVERLAY[0] is not None or busy()
    with _stage('serialize', 'preview.clear_for_save', 'overlay removed for the save'):
        # Not clear(): the lane's own snapshot is a saveCopy, and superseding the lane here cancelled the
        # very preview that asked for it. The overlay is what must not be saved; a request in flight is not.
        _remove_overlay()
    restore = _RESTORE[0]
    if wanted and restore is not None:
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, restore)


def save_must_clear(overlay) -> bool:
    """Whether a save must take the preview down first (PLAN-021 2B).

    Only switches the overlay turned off would be saved wrongly (as hidden bodies). A body hidden by the
    pickable draw style (A1-06) keeps its switch and visibility, and Coin nodes are never saved, so such an
    overlay stays: every preview snapshot (a ``saveCopy``) used to remove it and ask for the preview again.
    """
    if overlay is None:
        return True  # a background job may be running; BUG-332's cancel-and-restore stands
    return bool(overlay[2])


def _scoped_sync() -> bool:
    """Preference ``ScopedSyncPreview`` (default on): the synchronous preview clones only its scope."""
    import FoamApp
    try:
        return FoamApp.ParamGet('User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance').GetBool(
            'ScopedSyncPreview', True)
    except AttributeError:  # a FoamCAD without the parameter store (unit-test stub): the full copy, as before
        return False


def show(command_id, params):
    import FoamApp
    import FoamGui
    from pivy import coin
    from foamcad.facade import Actor, Command, Source
    from foamcad.facade.preview import geometry_preview
    from .commands import session
    from uuid import uuid4
    import time

    document = FoamApp.ActiveDocument
    if document is None:
        return None
    if isinstance(params.get("base"), str) or isinstance(params.get("targets"), (list, tuple)):
        from .open_part import component_base  # BUG-3686: the preview names a component pick as invoke does
        params = component_base(params, document, FoamGui.Selection.getSelectionEx("", 0))
    from .preview_jobs import announce_pending
    announce_pending(document)  # BUG-1660: a heavy document shows its pending cue before the work below
    facade = session(document)
    from .history_observer import install, suspend_all
    with _stage('reconcile', 'history_observer.reconcile', 'native changes before preview'):
        install().reconcile(document, "Native changes before preview")
    from .preview_jobs import enabled_for, note_synchronous, submit
    from . import preview_jobs as _jobs
    # The lane delivers through the tool's callback. A caller with none (a panel reading the plan of a rename,
    # an interface pairing) needs the answer now, so it keeps the synchronous path.
    backend = None if facade._policy.extensions or _jobs._CALLBACK is None else backend_for(document, facade)
    if backend is not None:
        return show_in_lane(document, facade, command_id, params, backend)  # PLAN-019 P5 L-A
    if not facade._policy.extensions and enabled_for(document, command_id):
        # Snapshot and queue only; no native model object leaves this thread.
        return submit(document, facade, command_id, params)
    from .toolmode import selection_quiet
    selected = _selection_snapshot(FoamGui.Selection)
    scope = None
    if _scoped_sync():
        from .preview_jobs import preview_scope
        try:  # BUG-1651/1711: clone what the edit touches, not the whole model (None = whole document)
            scope = preview_scope(document, command_id, params)
        except Exception:  # noqa: BLE001 - a scope that cannot be computed is a full copy
            scope = None
    with selection_quiet():  # BUG-1410: the clear and restore are not a pick
        try:
            started = time.monotonic()
            with suspend_all(), _stage('compute', 'facade.preview.geometry_preview', 'synchronous on the GUI thread'):
                result = geometry_preview(facade, Command(
                    command_id=command_id, actor=Actor.USER, source=Source.GUI,
                    expected_revision=facade.head, idempotency_key='preview-' + uuid4().hex,
                    params=params), **({} if scope is None else {'scope': scope}))
            display(document, result, scope)
            note_synchronous(document, time.monotonic() - started)
        finally:
            _restore_private_preview_selection(document, FoamGui.Selection, selected)
    return result


def _start_camera(FoamGui):
    """The active view still has the camera a new view starts with (nothing framed it)."""
    from .native_calls import is_unframed_camera
    try:
        camera = FoamGui.ActiveDocument.ActiveView.getCameraNode()
        height = camera.height.getValue() if hasattr(camera, 'height') else None
        return is_unframed_camera(camera.position.getValue().getValue(),
                                  camera.orientation.getValue().getValue(), height)
    except Exception:  # noqa: BLE001 - no 3D view to read: frame as before
        return True


def _out_of_view(FoamGui, coin, node) -> bool:
    """BUG-5193: the middle of the drawn preview is off screen (a mirrored copy far across the plane)."""
    try:
        view = FoamGui.ActiveDocument.ActiveView
        width, height = view.getSize()
        action = coin.SoGetBoundingBoxAction(coin.SbViewportRegion(width, height))
        action.apply(node)
        box = action.getBoundingBox()
        if box.isEmpty():
            return False
        import FoamApp
        x, y = view.getPointOnViewport(FoamApp.Vector(*box.getCenter().getValue()))
    except Exception:  # noqa: BLE001 - no 3D view to read: leave the camera
        return False
    return not (0 <= x <= width and 0 <= y <= height)


def display(document, result, scope=None):
    """Install a validated preview on the GUI owner thread.

    ``scope``: the object names a scoped preview recomputed; only those are
    hidden under the overlay (D-02). None means the whole document.
    """
    import FoamGui
    from pivy import coin
    _remove_overlay()  # Failed/empty results must not leave an earlier valid overlay.
    drop_held()
    node = coin.SoSeparator()
    pick = coin.SoPickStyle()
    pick.style = coin.SoPickStyle.UNPICKABLE
    node.addChild(pick)
    # M7 D-B043-6: the overlay wins the depth test over a face it lies on (the picked face's highlight under an
    # untrim or rebuild result showed through it as a stray patch)
    offset = coin.SoPolygonOffset()
    offset.factor, offset.units = -1.0, -1.0
    node.addChild(offset)
    shared_geometry = {}
    unchanged = set()   # BUG-2403: bodies the preview leaves as they are; their own view stays on screen
    drawn = set()       # BUG-4277: objects the overlay draws again
    for artifact in result.artifacts:
        if artifact.kind != 'geometry-preview':
            continue
        if artifact.payload.get('unchanged'):
            unchanged.add(artifact.payload.get('object'))
            continue
        key = artifact.payload.get('geometry_key')
        geometry = shared_geometry.get(key) if key else None
        if geometry is None:
            with _stage('tessellate', 'preview.display', 'inventor parse (SoDB.readAll)'):
                source = coin.SoInput()
                source.setBuffer(artifact.payload['inventor'])
                geometry = coin.SoDB.readAll(source)
            if key and geometry is not None:
                shared_geometry[key] = geometry
        if geometry is not None:
            instance = coin.SoSeparator()
            appearance = _PULL_MATERIALS.get(
                artifact.payload.get('role'), _DEFAULT_MATERIAL)
            role_material = coin.SoMaterial()
            role_material.diffuseColor = appearance[0]
            role_material.transparency = appearance[1]
            role_material.setOverride(True)
            instance.addChild(role_material)
            if artifact.payload.get('role') == 'area':  # its back, unlit on some graphics cards, looks as its front
                light = coin.SoLightModel()
                light.model = coin.SoLightModel.BASE_COLOR
                light.setOverride(True)
                instance.addChild(light)
            placement = artifact.payload.get('placement')
            if placement:
                transform = coin.SoTransform()
                transform.translation.setValue(*placement['position'])
                transform.rotation.setValue(coin.SbRotation(*placement['rotation']))
                instance.addChild(transform)
            instance.addChild(geometry)
            node.addChild(instance)
            drawn.add(artifact.payload.get('object'))
    # r116: the pick style and the polygon offset are not geometry; a refused or empty result has neither drawn
    # (with `> 1` it installed an empty overlay that hid the model, the refusal looking like a stale preview)
    if node.getNumChildren() > 2:
        with _stage('display', 'preview.display', 'attach overlay'):
            root = scene_root(FoamGui)
            root.addChild(node)
        switches, styles = [], []
        # Register ownership before hiding anything. A partial display failure
        # can then restore exactly the switches we touched, without resetting
        # unrelated native showability/isolation state in any document.
        _OVERLAY[0] = (root, node, switches, styles)
        try:
            with _stage('display', 'preview.display', 'hide covered bodies'):
                kept = unchanged | drawn
                # BUG-5184: a selected body's highlight is drawn through the pickable hide; behind a zone split's
                # see-through fluid it covered the zone, so the split body is switched off
                see_through = any(a.payload.get('role') == 'surround' for a in result.artifacts
                                  if a.kind == 'geometry-preview')
                for obj in document.Objects:
                    if (scope is not None and obj.Name not in scope) or (unchanged and obj.Name in unchanged):
                        continue
                    if _keeps_members(obj, kept) and obj.Name not in drawn:
                        continue  # BUG-4277: hiding the group would hide its kept members with it
                    if unchanged and _shows_body(obj, unchanged):
                        continue  # PLAN-037: a kept Body is drawn by its features: hiding its Tip hid the Body
                    view = getattr(obj, 'ViewObject', None)
                    switch = getattr(view, 'SwitchNode', None)
                    if switch is None or switch.whichChild.getValue() < 0:
                        continue  # already hidden: nothing to hide or restore
                    if hasattr(obj, 'Shape') and not see_through:
                        hidden = _hide_pickable(view, coin)  # A1-06: the body stays pickable
                        if hidden is not None:
                            styles.append(hidden)
                            continue
                    switches.append((switch, switch.whichChild.getValue()))
                    switch.whichChild = -1
        except Exception:
            _remove_overlay()
            raise
        # An empty document starts at a tiny origin-centered camera scale.
        # Frame its first geometry so the preview can actually be assessed,
        # but only from that start camera: a view the user framed stays put
        # (P24-W1F2-001: the fit moved the view between two Wall clicks).
        # BUG-5193: a mirrored copy off screen is shown by a fit, or the preview shows nothing at all.
        if not any(hasattr(obj, 'Shape') and not obj.Shape.isNull()
                   and not any(getattr(parent, 'TypeId', '') == 'App::Origin'
                               for parent in getattr(obj, 'InList', ()))
                   for obj in document.Objects) and _start_camera(FoamGui) or (
                       'MIRROR' in str(getattr(result, 'command_id', '')) and _out_of_view(FoamGui, coin, node)):
            from .native_calls import fit_active  # BUG-1536: serialised native fit

            fit_active()
    return result


# ---------------------------------------------------------------------------------------------------------
# PLAN-019 P5 L-A: the preview lane.
#
# A handle drag asks for a new preview on every value change. Computed on the GUI thread, each costs 75 ms
# (median) to 3 s (pavilion), so the handle stutters. The lane keeps the GUI thread at O(1) per value: it notes
# the latest value and a backend computes it elsewhere (the scheduler's preview class). The newest value wins:
# one request is queued at most, a result older than the newest one already shown is dropped, and Esc / Enter /
# a tool change (`clear()`) supersede everything in flight so a late result is never shown.
#
# `LaneState` is pure logic (no Qt, no FoamApp); `PreviewLane` adds the backend and the display. The backend
# interface (`backend_for` returns None until the scheduler provides it, and `show()` then keeps today's paths):
#
#   backend.submit_preview(document, facade, command_id, params, then) -> handle
#       Never blocks. Computes the exact preview of `command_id` with `params` away from the GUI thread and calls
#       `then(result, scope)` on the GUI thread (`scope`: the object names the preview replaced, or None) with a
#       `CommandResult` carrying `geometry-preview` artifacts, or `then(None, None)` when it was cancelled.
#       `handle.cancel()` is idempotent. The preview never touches the document, the journal or the undo stack.
# ---------------------------------------------------------------------------------------------------------
# BUG-2454: a new value cancels a preview that has been in flight this long and is submitted at once. Previews under
# it land and keep a drag updating (a ~3 s one every 3 s; cancelling it would show nothing and cost a worker kill and a
# replica re-snapshot per value); past it a stale preview is not worth waiting for. Keep it >= the scheduler's
# `Scheduler.preview_kill_after_s`, so a lane cancel kills the worker instead of leaving it running abandoned.
CANCEL_INFLIGHT_AFTER_S = 5.0


class LaneState:
    """Coalescing, ordering and staleness rules of one tool's preview session. Pure Python."""

    def __init__(self):
        self.generation = 0     # bumped by supersede(): every result of an older generation is stale
        self.seq = 0            # last request number issued
        self.queued = None      # (seq, payload): the one request waiting for the backend
        self.inflight = None    # (seq, generation) the backend is computing
        self.displayed_seq = 0  # newest request whose result is on screen
        self.closed = False
        self.coalesced = 0      # requests replaced in the queue before they started
        self.stale = 0          # results dropped
        self.cancelled_seq = 0  # BUG-2454: requests up to this one were cancelled for a newer value; never shown
        self.superseded = 0     # requests cancelled in flight for a newer value

    def request(self, payload) -> int:
        """Note the newest value; it replaces a queued older one. O(1), never waits."""
        self.seq += 1
        if self.queued is not None:
            self.coalesced += 1
        self.queued = (self.seq, payload)
        return self.seq

    def take(self):
        """The next request for the backend, or None (nothing queued, one already in flight, or closed)."""
        if self.closed or self.queued is None or self.inflight is not None:
            return None
        seq, payload = self.queued
        self.queued = None
        self.inflight = (seq, self.generation)
        return seq, self.generation, payload

    def result(self, seq: int, generation: int) -> str:
        """`display` or `drop_stale` for a finished request. A newer request may be queued: the older result
        is still shown (it is closer to the handle than what is on screen) and `take` follows."""
        if self.inflight == (seq, generation):
            self.inflight = None
        if seq <= self.cancelled_seq:
            return "superseded"
        if self.closed or generation != self.generation or seq <= self.displayed_seq:
            self.stale += 1
            return "drop_stale"
        self.displayed_seq = seq
        return "display"

    def supersede(self) -> None:
        """Esc, Enter, a tool change or a new document: nothing requested so far may be shown any more."""
        self.generation += 1
        self.queued = None
        self.inflight = None

    def cancel_inflight(self):
        """BUG-2454: a newer value replaces the request in flight; its result is never shown. Returns its seq."""
        if self.inflight is None:
            return None
        seq = self.inflight[0]
        self.inflight = None
        self.cancelled_seq = max(self.cancelled_seq, seq)
        self.superseded += 1
        return seq

    def close(self) -> None:
        self.supersede()
        self.closed = True


class PreviewLane:
    """One document's session: `LaneState` + a backend + the display, all on the GUI thread."""

    def __init__(self, backend, display_fn, clock=None, valid=None, ghost=None, defer=None):
        import time
        self.state = LaneState()
        #: BUG-3160: `defer(seconds, fn)` runs fn later on the GUI thread. A value queued behind a slow preview is
        #: then submitted when that preview passes CANCEL_INFLIGHT_AFTER_S, not only when another value arrives.
        self._defer = defer
        self._ghost = ghost     # BUG-2403 stage 1: `show(document, command_id, params) -> bool` and `clear()`
        self.ghost_seq = 0      # the request whose ghost is on screen (0: none)
        self.ghosts = []        # (seq, ms) per ghost shown
        self.backend = backend
        self._display = display_fn
        self._clock = clock or time.perf_counter
        self._valid = valid or (lambda _context: True)   # context -> still the model/selection the request saw
        self._handle = None
        self._submitted = 0.0   # when the request in flight went to the backend
        self.telemetry = []     # one dict per request that reached the backend
        self._asked = {}        # seq -> time of the request
        self._recontext = None  # (document, facade) -> a fresh context: a stale-dropped value is asked once more
        self._reasked = set()   # seqs that are such a second asking

    def request(self, document, facade, command_id, params, completed=None, context=None):
        """Every value change. Returns the seq; the preview arrives through `completed(result)`."""
        seq = self.state.request((document, facade, command_id, params, completed, context))
        if self._ghost is not None:
            began = self._clock()
            try:
                shown = bool(self._ghost.show(document, command_id, params))
            except Exception:  # noqa: BLE001 - no ghost is a slower preview, never a failed one
                shown = False
            self.ghost_seq = seq if shown else 0
            if shown:
                self.ghosts.append((seq, (self._clock() - began) * 1000.0))
        now = self._asked[seq] = self._clock()
        if self.state.inflight is not None and now - self._submitted >= CANCEL_INFLIGHT_AFTER_S:
            self._cancel_inflight(now)
        self._pump()
        if self._defer is not None and self.state.inflight is not None and self.state.queued is not None:
            self._defer(max(0.0, CANCEL_INFLIGHT_AFTER_S - (now - self._submitted)), self._cancel_if_stale)
        return seq

    def _cancel_if_stale(self):
        """BUG-3160: the deadline of a value waiting behind a slow preview: cancel that preview, submit the value."""
        now = self._clock()
        if (not self.state.closed and self.state.inflight is not None and self.state.queued is not None
                and now - self._submitted >= CANCEL_INFLIGHT_AFTER_S):
            self._cancel_inflight(now)
            self._pump()

    def _cancel_inflight(self, now):
        """BUG-2454: drop the slow request in flight for the newest value. No `completed` call: the tool keeps its
        "calculating" state for the new value, with no idle flicker and no error text."""
        handle, self._handle = self._handle, None
        old = self.state.cancel_inflight()
        self._asked.pop(old, None)
        self.telemetry.append({"seq": old, "queue_ms": 0.0, "compute_ms": (now - self._submitted) * 1000.0,
                               "action": "superseded"})
        if handle is not None:
            try:
                handle.cancel()     # the backend may call `then(None, None)` now; `_landed` ignores it
            except Exception:  # noqa: BLE001 - best effort; `cancelled_seq` already keeps the result off screen
                pass

    def _pump(self):
        item = self.state.take()
        if item is None:
            return
        seq, generation, (document, facade, command_id, params, completed, context) = item
        submitted = self._submitted = self._clock()

        def landed(result, scope=None):
            self._landed(seq, generation, result, scope, document, command_id, completed, context, submitted,
                         facade=facade, params=params)

        try:
            self._handle = self.backend.submit_preview(document, facade, command_id, params, landed)
        except Exception as exc:  # noqa: BLE001 - a backend that cannot take the request is a failed preview
            self.state.inflight = None
            if completed is not None:
                completed(self._failed(command_id, tr("Preview could not be started: %s") % (exc,)))

    def _landed(self, seq, generation, result, scope, document, command_id, completed, context, submitted,
                facade=None, params=None):
        action = self.state.result(seq, generation)
        if action == "superseded":      # recorded when it was cancelled; never displayed
            self._asked.pop(seq, None)
            self._pump()
            return
        record = {"seq": seq, "queue_ms": (submitted - self._asked.pop(seq, submitted)) * 1000.0,
                  "compute_ms": (self._clock() - submitted) * 1000.0, "action": action}
        if result is None:
            record["action"] = "cancelled"
        elif action == "display" and seq < self.ghost_seq:
            record["action"] = "behind_ghost"   # the ghost of a newer value is on screen; an older exact one never
        elif action == "display" and not self._valid(context):
            record["action"] = "drop_stale"     # the model or the selection changed under the request
            self.state.stale += 1
            # G-THICKEN-FULL: with no newer value queued nothing would ask again and the tool stayed "calculating"
            # (the Thicken arrow's click re-selects what lies behind it, BUG-297, after asking the flip preview).
            # Ask the same value once more against what is current now. BUG-4735: and again when that changed under the
            # second asking too: an empty click clears the selection and the panel puts its target back within 200 ms.
            if self._recontext is not None and self.state.queued is None:
                current = self._recontext(document, facade)
                if seq not in self._reasked or current != context:
                    retry = self.state.request((document, facade, command_id, params, completed, current))
                    self._reasked.add(retry)
                    self._asked[retry] = self._clock()
        elif action == "display":
            began = self._clock()
            try:
                self._display(document, result, scope)
            except Exception as exc:  # noqa: BLE001 - the tool gets a failed outcome, never an exception here
                record["action"] = "display_failed"
                result = self._failed(command_id, tr("Background preview could not be displayed: %s") % (exc,))
            record["display_ms"] = (self._clock() - began) * 1000.0
        if record["action"] in ("display", "display_failed"):
            self._clear_ghost()     # the exact preview, or the refusal's message, replaces the ghost
        self.telemetry.append(record)
        if record["action"] in ("display", "display_failed") and completed is not None:
            completed(result)
        elif (record["action"] == "cancelled" and action == "display" and self.state.queued is None
                and completed is not None):
            completed(self._cancelled(command_id))  # D2: cancelled from the job bar, so the card must not wait for it
        self._pump()    # the newest value that arrived meanwhile

    @staticmethod
    def _failed(command_id, message):
        from foamcad.facade.envelope import CommandResult, LifecycleState
        return CommandResult(status=LifecycleState.FAILED, command_id=command_id, message=message)

    @staticmethod
    def _cancelled(command_id):
        """PLANNED, so Done still applies the values; FAILED would block it, CANCELLED would ask again."""
        from foamcad.facade.envelope import CommandResult, LifecycleState
        return CommandResult(status=LifecycleState.PLANNED, command_id=command_id,
                             message=tr("Preview cancelled. Change a value to preview again, or apply without one."))

    def _clear_ghost(self):
        self.ghost_seq = 0
        if self._ghost is not None:
            try:
                self._ghost.clear()
            except Exception:  # noqa: BLE001 - the view may have closed
                pass

    def supersede(self):
        """Esc / Enter / `clear()`: drop what is queued and in flight, and cancel the backend's work."""
        self._clear_ghost()
        self.state.supersede()
        handle, self._handle = self._handle, None
        if handle is not None:
            try:
                handle.cancel()
            except Exception:  # noqa: BLE001 - best effort; the generation already makes the result stale
                pass

    def close(self):
        self.supersede()
        self.state.close()


class GhostView:
    """BUG-2403 stage 1 on screen: the cheap shape of the edit (`foamcad.facade.preview.ghost_pieces`) as an
    unpickable, translucent overlay over the unchanged model, on the GUI thread. No Boolean and no validity claim;
    the exact preview (or its refusal) replaces it."""

    def __init__(self):
        self.node = None    # (scene root, separator)

    def show(self, document, command_id, params):
        from foamcad.facade.preview import ghost_pieces
        self.clear()
        pieces = ghost_pieces(document, command_id, params)
        if not pieces:
            return False
        import FoamGui
        from pivy import coin
        from foamcad.cad.display_cache import display_deviation
        node = coin.SoSeparator()
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        node.addChild(pick)
        for role, shape in pieces:
            text = shape.writeInventor(Deviation=display_deviation(shape.BoundBox.DiagonalLength))
            source = coin.SoInput()
            source.setBuffer(text)  # BUG-3850: pivy keeps a pointer into the str; it must outlive readAll
            geometry = coin.SoDB.readAll(source)
            if geometry is None:
                continue
            colour, transparency = _PULL_MATERIALS.get(role, _DEFAULT_MATERIAL)
            material = coin.SoMaterial()
            material.diffuseColor = colour
            material.transparency = min(0.6, transparency + 0.3)    # lighter than the exact preview
            material.setOverride(True)
            instance = coin.SoSeparator()
            instance.addChild(material)
            instance.addChild(geometry)
            node.addChild(instance)
        root = scene_root(FoamGui)
        root.addChild(node)
        self.node = (root, node)
        return True

    def clear(self):
        previous, self.node = self.node, None
        if previous is not None:
            try:
                previous[0].removeChild(previous[1])
            except Exception:  # noqa: BLE001 - the view may have closed
                pass


GHOST = GhostView()
_LANES = {}     # document name -> PreviewLane


def lane_enabled() -> bool:
    """Preference ``PreviewLane`` (default on) and the scheduled execution mode. Off: today's paths."""
    import os
    if os.environ.get("FOAMCAD_EXECUTION", "scheduled").strip().lower() == "inline":
        return False
    import FoamApp
    try:
        return FoamApp.ParamGet('User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance').GetBool(
            'PreviewLane', True)
    except AttributeError:
        return False


def backend_for(document, facade):
    """The scheduler's preview backend, or None while the scheduler has none (today: `JobHost.submit_preview`
    does not exist)."""
    if not lane_enabled():
        return None
    try:
        from . import job_host
    except ImportError:
        return None
    host = job_host.host()
    if not hasattr(host, 'submit_preview'):
        return None
    try:  # BUG-4781: a worker copy with broken links refused or missed a preview whose OK works
        return host if job_host.links_ready(document) else None
    except Exception:  # noqa: BLE001 - links that cannot be followed
        return None


def _context(document, facade):
    from .options_host import _selection_stamp
    return (document, str(facade.head), _selection_stamp())


def _context_valid(context):
    """The active document, the model head and the selection are what the request saw (`preview_jobs._deliver`)."""
    import FoamApp
    from .commands import session
    from .options_host import _selection_stamp
    document, head, selection = context
    try:
        return (FoamApp.ActiveDocument is document and str(session(document).head) == head
                and _selection_stamp() == selection)
    except RuntimeError:
        return False


def _defer(seconds, fn):
    from PySide import QtCore  # noqa: PLC0415

    QtCore.QTimer.singleShot(int(seconds * 1000.0) + 1, fn)


def lane_for(document, backend):
    lane = _LANES.get(document.Name)
    # BUG-2457 candidate: a new document that reuses a closed one's name must not inherit its lane (the close drops
    # the old request in flight without `then`, so the inherited lane waited on a preview that never lands).
    if lane is None or lane.backend is not backend or getattr(lane, 'document', None) is not document:
        if lane is not None:
            lane.close()
        lane = _LANES[document.Name] = PreviewLane(backend, display, valid=_context_valid, ghost=GHOST, defer=_defer)
        lane._recontext = _context
        lane.document = document
    return lane


def supersede_lane():
    """`clear()` calls this: Esc, Enter and a tool change drop every preview still in flight."""
    for lane in _LANES.values():
        lane.supersede()


def lane_telemetry(document_name=None):
    """Per-request records of the lane (for the evidence checks)."""
    lane = _LANES.get(document_name) if document_name else next(iter(_LANES.values()), None)
    return list(lane.telemetry) if lane is not None else []


def show_in_lane(document, facade, command_id, params, backend):
    """The lane branch of `show()`: note the value and return the pending result at once."""
    from foamcad.facade.envelope import CommandResult, LifecycleState
    from . import preview_jobs
    callback, landed, asking = preview_jobs._CALLBACK, [], [True]

    def completed(result):
        # BUG-3756/4381: a request that lands while it is asked (a backend that refuses it at once) is this call's
        # answer: given to the callback now, the "calculating" result returned below replaced it on the card for good
        if asking[0]:
            landed.append(result)
        elif callback is not None:
            callback(result)

    lane_for(document, backend).request(document, facade, command_id, params, completed, _context(document, facade))
    asking[0] = False
    if landed:
        return landed[-1]
    return CommandResult(status=LifecycleState.RUNNING, command_id=command_id,
                         message=tr('Calculating exact preview in background; model unchanged.'))
