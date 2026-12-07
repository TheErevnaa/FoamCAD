# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 M4 (frame time on very large models): bounding boxes while the camera moves.

Drawing 10,000 bodies costs about 110 ms a frame on this hardware because every body is its own
group of Coin nodes and GL draw calls (faces, edges, points), however few triangles it has. While
the camera moves (orbit, pan, zoom, a view change) a model with at least ``FastOrbitMinObjects``
visible bodies is therefore drawn as one batch of shaded bounding boxes. Shortly after the camera
stops (``SETTLE_MS``) the view redraws the real scene, so the settled image is the unchanged,
full-quality one. The status bar says so while the boxes show.

It is OFF by default (BUG-2218: sketches, datums and annotations vanish while the boxes show).
Preferences > FoamCAD > Performance turns it on and sets the size at which it starts. Even when on,
it never engages while a sketch is in edit mode, a task dialog is open, or a FoamCAD tool, preview
or in-place edit owns the view (``blocked_reason``), and "size" counts visible solid bodies and
links (``body_bounds.visible_bodies``), not every object in the document.

The 3D view is not restructured beyond one wrapper: the viewer's ``ObjectGroup`` is placed in a
``SoSwitch`` that follows ``SoSwitchElement``, and a render callback in front of it picks child 0
(the real scene) or child 1 (the boxes) for the OpenGL render pass only. Picking, bounding-box and
every other action keep seeing the real scene. Nothing in the document changes and nothing is
recorded for undo. The boxes come from ``foamcad.cad.body_bounds`` (each visible body or link) in
slices of a few milliseconds on the event loop, and rebuilt after the document changes.
"""

from __future__ import annotations

import time

try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
try:
    from . import doc_scoped as _ds
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    try:
        import doc_scoped as _ds  # type: ignore[no-redef]
    except ImportError:  # loaded by file path (test_interaction_lod), with the module root on sys.path
        from Gui import doc_scoped as _ds  # type: ignore[no-redef]

ROOT = "User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance"
DEFAULT_ENABLED = False  # opt-in: the boxes hide sketches, datums and annotations while the camera moves
DEFAULT_MIN_OBJECTS = 1000
SETTLE_MS = 250  # the camera must rest this long before the full scene is drawn again
SLICE_S = 0.012  # one slice of box building holds the event loop for at most this long
MESSAGE = "Moving: large model shown as bounding boxes; full detail returns when the view stops"

# (document name, id(view)) -> ViewLod. A state holds its view's scene root (getSceneGraph keeps a reference), so a
# stale one keeps a whole closed scene graph alive. It goes, detached, when its document closes or a new document
# takes the name, and when its view closes (`_drop_closed_views`), so it never answers for a new view that
# happens to get the dead one's id (BUG-2576).
_STATES = _ds.KeyedStore(lambda _key, state: state.detach())
_DIRTY: dict = {}  # document name -> change counter
_OBSERVER = [None]
_TIMER = [None]

# the 24 vertices of a box as (x pick, y pick, z pick, nx, ny, nz); 0 = min, 1 = max
_FACES = (
    ((0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0), (0, 0, -1)),
    ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1), (0, 0, 1)),
    ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1), (0, -1, 0)),
    ((0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0), (0, 1, 0)),
    ((0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0), (-1, 0, 0)),
    ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1), (1, 0, 0)),
)


def settings() -> tuple[bool, int]:
    """``(enabled, minimum visible bodies)`` from the Performance preferences."""
    import FoamApp

    prefs = FoamApp.ParamGet(ROOT)
    return prefs.GetBool("FastOrbit", DEFAULT_ENABLED), max(0, prefs.GetInt("FastOrbitMinObjects", DEFAULT_MIN_OBJECTS))


def blocked_reason(*, in_edit=False, dialog=False, tool=False) -> str:
    """Why the boxes must not show right now ("" when they may). Pure, so it is unit-tested."""
    if in_edit:
        return "an object is in edit mode"
    if dialog:
        return "a task dialog is open"
    if tool:
        return "a FoamCAD tool or preview owns the view"
    return ""


def should_attach(enabled: bool, bodies: int, minimum: int) -> bool:
    """Whether a view gets the box switch: opted in and at least *minimum* visible bodies."""
    return bool(enabled) and bodies > 0 and bodies >= minimum


def _probe(module, name, *args):  # pragma: no cover - application integration
    import importlib

    try:
        return getattr(importlib.import_module("Gui." + module), name)(*args)
    except Exception:  # noqa: BLE001 - a probe that fails never blocks
        return None


def current_block(document_name) -> str:  # pragma: no cover - application integration
    """:func:`blocked_reason` for the live application."""
    in_edit = dialog = False
    try:
        import FoamGui

        in_edit = FoamGui.getDocument(document_name).getInEdit() is not None
        dialog = bool(FoamGui.Control.activeDialog())
        if not dialog and hasattr(FoamGui.Control, "activeTaskDialog"):
            dialog = FoamGui.Control.activeTaskDialog() is not None
    except Exception:  # noqa: BLE001
        pass
    tool = bool(
        _probe("toolmode", "armed") is not None
        or _probe("preview_jobs", "busy")
        or _probe("face_focus", "active")
        or _probe("context_edit", "active") is not None
        or _probe("sketch_station", "active", document_name) is not None
    )
    return blocked_reason(in_edit=in_edit, dialog=dialog, tool=tool)


def box_vertices(bounds):
    """``(points, normals)``: the 24 vertices and per-vertex normals of an axis-aligned box.

    *bounds* is ``(xmin, ymin, zmin, xmax, ymax, zmax)``. Counter-clockwise seen from outside.
    """
    x0, y0, z0, x1, y1, z1 = bounds
    lo, hi = (x0, y0, z0), (x1, y1, z1)
    points, normals = [], []
    for *corners, normal in _FACES:
        for cx, cy, cz in corners:
            points.append((hi[0] if cx else lo[0], hi[1] if cy else lo[1], hi[2] if cz else lo[2]))
            normals.append(normal)
    return points, normals


class _Observer:
    """Counts document changes so the boxes are rebuilt when a body moves, appears or goes."""

    def _bump(self, obj, *_rest):
        try:
            name = obj.Document.Name
        except Exception:  # noqa: BLE001
            return
        _DIRTY[name] = _DIRTY.get(name, 0) + 1

    slotChangedObject = slotCreatedObject = slotDeletedObject = _bump  # noqa: N815 - FoamCAD API


def _slot_of(root, name: str = "", node=None):
    """(parent, index) of the node named ``name`` (or ``node`` itself) below ``root``, wherever a wrapper put it
    (every switch child searched); (None, -1) when it is not there."""
    from pivy import coin

    search = coin.SoSearchAction()
    if node is not None:
        search.setNode(node)
    else:
        search.setName(coin.SbName(name))
    search.setInterest(coin.SoSearchAction.FIRST)
    search.setSearchingAll(True)
    search.apply(root)
    path = search.getPath()
    if path is None or path.getLength() < 2:
        return None, -1
    parent = path.getNodeFromTail(1)
    return parent, parent.findChild(path.getTail())


class ViewLod:
    """The level-of-detail switch of one 3D view."""

    def __init__(self, view, document_name):
        self.view = view
        self.document_name = document_name
        self.active = False
        self.last_camera = None
        self.ready_for = None  # the _DIRTY value the boxes were built for
        self.count = 0
        self.building = None  # generator while a rebuild runs
        self.build_for = None
        self.switch = self.group = self.callback = self.root = self.boxes = None
        self.timer = None
        self.shown = 0
        self.seen = None
        self.last_use_boxes = False
        self.settles = 0  # times the full scene was brought back after the camera stopped
        self.bodies = 0  # visible bodies and links, for the attach threshold
        self.bodies_for = None
        self.last_change = 0.0  # perf_counter of the last camera change seen while boxes were showing
        self.blocked = ""

    # ------------------------------------------------------------------ scene graph
    def attach(self) -> bool:
        from pivy import coin
        from PySide import QtCore

        root = self.view.getSceneGraph()
        # PLAN-028: the viewport effects may have wrapped the model slot (FoamCADShadows); find it below them too
        parent, index = _slot_of(root, name="ObjectGroup")
        if parent is None:
            return False
        group = parent.getChild(index)
        switch = coin.SoSwitch()
        switch.setName("FoamCADInteractionLod")
        switch.whichChild = coin.SO_SWITCH_INHERIT
        boxes = coin.SoSeparator()
        boxes.setName("FoamCADInteractionBoxes")
        # the viewer asks the whole scene for its bounding box on every frame (clip planes); caching it here
        # keeps that answer until something below changes, which a camera move never does
        holder = coin.SoSeparator()
        holder.setName("FoamCADInteractionHolder")
        holder.renderCaching = coin.SoSeparator.OFF
        holder.boundingBoxCaching = coin.SoSeparator.ON
        holder.addChild(group)
        switch.addChild(holder)
        switch.addChild(boxes)
        callback = coin.SoCallback()
        callback.setCallback(self._render)
        # An explicit outer switch sets SoSwitchElement to 0 for EVERY action (an INHERIT switch with no
        # element set traverses nothing), so picking, bounding boxes and primitive counts see the real
        # scene; only the render callback inside it may choose the boxes, for OpenGL render passes.
        outer = coin.SoSwitch()
        outer.setName("FoamCADInteractionLodOuter")
        outer.whichChild = 0
        inner = coin.SoGroup()
        inner.addChild(callback)
        inner.addChild(switch)
        outer.addChild(inner)
        parent.replaceChild(index, outer)
        self.outer, self.holder = outer, holder
        self.root, self.group, self.switch, self.callback, self.boxes = root, group, switch, callback, boxes
        self.timer = QtCore.QTimer()
        self.timer.setSingleShot(True)
        self.timer.setInterval(SETTLE_MS)
        self.timer.timeout.connect(self._settle)
        return True

    def detach(self) -> None:
        try:
            if self.timer is not None:
                self.timer.stop()
            if self.root is not None:
                parent, index = _slot_of(self.root, node=self.outer)
                if parent is not None:
                    parent.replaceChild(index, self.group)
                    self.holder.removeChild(self.group)
        except Exception:  # noqa: BLE001 - the view closed first
            pass
        self.root = self.switch = self.callback = self.outer = None
        self.active = False

    # ------------------------------------------------------------------ render pass
    def _render(self, _data, action) -> None:
        from pivy import coin

        try:
            if not action.isOfType(coin.SoGLRenderAction.getClassTypeId()):
                return
            camera = self.view.getCameraNode()
            key = (camera.orientation.getValue().getValue(), camera.position.getValue().getValue(),
                   camera.height.getValue() if hasattr(camera, "height") else 0.0)
            previous, self.last_camera = self.last_camera, key
            self.blocked = current_block(self.document_name)
            if self.blocked:
                if self.active:  # a sketch / tool / dialog took the view: this very frame is the real scene
                    self.active = False
                    self.timer.stop()
                    self.settles += 1
                    self._announce(False)
                use_boxes = False
            else:
                if previous is not None and key != previous and self._boxes_current():
                    if not self.active:
                        self.active = True
                        self._announce(True)
                    self.last_change = time.perf_counter()
                    self.timer.start()  # only a camera change extends the settle window
                use_boxes = self.active and self._boxes_current()
            self.last_use_boxes = use_boxes
            if use_boxes:
                self.shown += 1
            coin.SoSwitchElement.set(action.getState(), 1 if use_boxes else 0)
        except Exception:  # noqa: BLE001 - never break a render
            pass

    def _boxes_current(self) -> bool:
        return self.count > 0 and self.ready_for == _DIRTY.get(self.document_name, 0)

    def _settle(self) -> None:
        if not self.active:
            return
        self.active = False
        self.last_use_boxes = False
        if self.timer is not None:
            self.timer.stop()
        self.settles += 1
        self._announce(False)
        try:
            self.switch.touch()  # one redraw of the full scene
        except Exception:  # noqa: BLE001
            pass
        try:
            self.view.redraw()
        except Exception:  # noqa: BLE001
            pass

    def _announce(self, on) -> None:
        try:
            import FoamGui

            bar = FoamGui.getMainWindow().statusBar()
            bar.showMessage(tr(MESSAGE)) if on else bar.clearMessage()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ building the boxes
    def start_build(self, document) -> None:
        self.build_for = _DIRTY.get(self.document_name, 0)
        self.building = self._build(document)

    def step(self) -> bool:
        """Run one slice of the build; True while more remains."""
        if self.building is None:
            return False
        try:
            next(self.building)
            return True
        except StopIteration:
            self.building = None
            return False
        except Exception:  # noqa: BLE001 - leave the real scene in charge
            self.building = None
            self.count = 0
            return False

    def _build(self, document):
        from pivy import coin
        from foamcad.cad.body_bounds import body_bounds, visible_bodies

        bodies = visible_bodies(document)
        coords, normals = coin.SoCoordinate3(), coin.SoNormal()
        faces = coin.SoIndexedFaceSet()
        indices, point_count, boxes = [], 0, 0
        deadline = time.perf_counter() + SLICE_S
        pending_points, pending_normals = [], []
        for obj in bodies:
            bounds = body_bounds(obj)
            if bounds is not None:
                points, vectors = box_vertices(bounds)
                pending_points.extend(points)
                pending_normals.extend(vectors)
                base = point_count
                for quad in range(6):
                    start = base + quad * 4
                    indices.extend((start, start + 1, start + 2, start + 3, -1))
                point_count += 24
                boxes += 1
            if time.perf_counter() > deadline:
                yield
                deadline = time.perf_counter() + SLICE_S
        unpickable = coin.SoPickStyle()
        unpickable.style = coin.SoPickStyle.UNPICKABLE  # picking only ever sees the real scene
        material = coin.SoMaterial()
        material.diffuseColor = (0.62, 0.67, 0.74)
        hints = coin.SoShapeHints()
        hints.vertexOrdering = coin.SoShapeHints.COUNTERCLOCKWISE
        hints.shapeType = coin.SoShapeHints.UNKNOWN_SHAPE_TYPE
        binding = coin.SoNormalBinding()
        binding.value = coin.SoNormalBinding.PER_VERTEX_INDEXED
        if pending_points:
            coords.point.setValues(0, len(pending_points), pending_points)
            yield
            normals.vector.setValues(0, len(pending_normals), pending_normals)
            yield
            faces.coordIndex.setValues(0, len(indices), indices)
        self.boxes.removeAllChildren()
        if boxes:
            for node in (unpickable, material, hints, binding, coords, normals, faces):
                self.boxes.addChild(node)
        self.count = boxes
        self.ready_for = self.build_for


def _tick() -> None:
    """Once a second: attach to the active view when the model is large, and keep the boxes current."""
    import FoamApp
    import FoamGui

    enabled, minimum = settings()
    view = FoamGui.activeView()
    document = FoamApp.ActiveDocument
    if view is None or document is None or not hasattr(view, "getSceneGraph"):
        return
    _drop_closed_views()
    key = (document.Name, id(view))
    state = _STATES.get(key)
    if state is None:
        if not enabled or not should_attach(enabled, _body_count(document), minimum):
            return
        state = ViewLod(view, document.Name)
        try:
            if not state.attach():
                return
        except Exception:  # noqa: BLE001 - an unexpected scene graph: leave the view alone
            return
        _STATES[key] = state
    elif not should_attach(enabled, _body_count(document, state), minimum):
        was_active = state.active
        state.detach()  # opted out, or the model shrank below the threshold: the plain scene again
        if was_active:
            state._announce(False)
        _STATES.pop(key)
        return
    if state.active and time.perf_counter() - state.last_change > 2 * SETTLE_MS / 1000.0:
        state._settle()  # watchdog: the settle timer never fired
    now = _DIRTY.get(document.Name, 0)
    if state.building is None and state.ready_for != now:
        if state.seen == now:  # no change since the last tick: a quiet moment to build
            state.start_build(document)
            pump(state)
        state.seen = now


def _drop_closed_views() -> None:
    """Detach and forget the states whose view closed while its document stayed open."""
    for key in _STATES.keys():
        state = _STATES.get(key)
        try:
            state.view.getSceneGraph()
        except RuntimeError:  # "Cannot access attribute ... of deleted object"
            _STATES.pop(key)
            state.detach()


def _body_count(document, state=None) -> int:
    """Visible bodies and links; recounted only after the document changed."""
    from foamcad.cad.body_bounds import visible_bodies

    now = _DIRTY.get(document.Name, 0)
    if state is not None and state.bodies_for == now:
        return state.bodies
    count = len(visible_bodies(document))
    if state is not None:
        state.bodies, state.bodies_for = count, now
    return count


def pump(state) -> None:
    """Run build slices on the event loop, one per turn, until the boxes are built."""
    from PySide import QtCore

    def run():
        if state.step():
            QtCore.QTimer.singleShot(0, run)

    QtCore.QTimer.singleShot(0, run)


def state_for_active_view():
    """The ViewLod of the active view (for the live checks)."""
    import FoamGui

    view = FoamGui.activeView()
    for key in _STATES.keys():
        if view is not None and key[1] == id(view):
            return _STATES.get(key)
    return None


def install() -> None:  # pragma: no cover - application integration
    if _TIMER[0] is not None:
        return
    import FoamApp
    from PySide import QtCore

    _OBSERVER[0] = _Observer()
    FoamApp.addDocumentObserver(_OBSERVER[0])
    timer = QtCore.QTimer()
    timer.setInterval(1000)
    timer.timeout.connect(lambda: _guarded_tick())
    timer.start()
    from .idle_gate import manage  # BUG-2525: asleep while idle with nothing to build or settle

    manage(timer, quiet=_quiet)
    _TIMER[0] = timer


def _quiet() -> bool:
    """BUG-2525: no view mid-interaction, building, or behind its document's changes: the tick has nothing to do."""
    for key in _STATES.keys():
        state = _STATES.get(key)
        if state is not None and (state.active or state.building is not None
                                  or state.ready_for != _DIRTY.get(key[0], 0)):
            return False
    return True


def _guarded_tick() -> None:  # pragma: no cover - application integration
    try:
        _tick()
    except Exception:  # noqa: BLE001 - a periodic helper must never raise into Qt
        pass
