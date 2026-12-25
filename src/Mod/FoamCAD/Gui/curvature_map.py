# SPDX-License-Identifier: LGPL-2.1-or-later
"""Curvature map and comb display on Part shapes (SM-32). A view effect only.

`foamcad.cad.curvature_map` gives the values; this module draws them:

* **map**: a copy of Part's own triangles (the face set's ``coordIndex``) put
  right after the face set, coloured PER_VERTEX_INDEXED. It reuses Part's
  coordinates and normals and draws at the same depth (LEQUAL), so it shades
  like the body and adds no geometry. Part's ``partIndex`` says which face
  each triangle belongs to; each face has its own vertices, so a colour jump
  at a seam is a real curvature jump, never smoothing across faces;
* **comb**: teeth and their envelope in an annotation at the end of the
  object's root, so they draw on top in every draw mode and on curves
  without faces.

Values come from the shape at identity placement, in the coordinates Part
tessellates in; the object's placement transform then applies to both.
Nothing in the document changes and picking still reaches the body underneath
(both overlays are unpickable). Removing them restores the view exactly.
"""

from __future__ import annotations

import time
import types

try:
    from foamcad.cad import curvature_map as values_of
except ImportError:  # pragma: no cover - flat import path
    import foamcad.cad.curvature_map as values_of  # type: ignore[no-redef]

try:
    from . import face_hide as _fh
    from . import doc_scoped as _ds
    from . import follow_model
except ImportError:  # pragma: no cover - flat import path
    import face_hide as _fh  # type: ignore[no-redef]
    import doc_scoped as _ds  # type: ignore[no-redef]
    import follow_model  # type: ignore[no-redef]

#: Comb teeth and envelope colour (magenta: stands off every map colour).
COMB_COLOUR = (0.85, 0.0, 0.85)

def _dropped(document_name, display):
    """The document closed or was replaced (BUG-2576): take the display out of the scene."""
    _fh.unwatch_mesh(("curvature_map", document_name))
    follow_model.unwatch(("curvature_map", document_name))
    display.remove()


#: Document name -> the display the Curvature Map toggle keeps on; dropped when the document closes (BUG-2576).
_ACTIVE = _ds.KeyedStore(_dropped)

#: (document name, object name) -> (mesh stamp, {face index: [(k1, k2) or None per vertex]}): the principal
#: curvatures a worker read at the object's view-mesh vertices (BUG-2653). Every quantity and range is coloured from
#: them without asking again; a new mesh (another stamp) asks again. Dropped when the document closes.
_PRINCIPAL = _ds.KeyedStore()

#: (document name, object name) -> ((shape hash, edges, teeth per edge), {"edges", "box"}): comb teeth a worker
#: read (BUG-2656); the display only scales them and draws lines. Dropped when the document closes.
_TEETH = _ds.KeyedStore()

#: (document name, object name) -> (mesh stamp, {face index: sorted view-vertex indices}): `face_vertices` of the
#: object's current mesh, built once per mesh (BUG-2669: 40-200 ms of the pavilion's capture turns, built again by the
#: capture's draw after its read had built them). Dropped when the document closes.
_FACES = _ds.KeyedStore()

#: BUG-2669: triangles or vertices per step of a sliced mesh read, and the GUI time `MapRequest` gives its steps per
#: event-loop turn. A step of the pavilion's mesh is ~5-30 ms of Python, so no turn nears the 250 ms budget.
SLICE = 4096
STEP_BUDGET_S = 0.05

#: The operation that reads them (a read: no revision, no undo step; never instant, so it runs in a worker).
OPERATION = "CAD.CURVATURE"


def _coin():
    from pivy import coin  # noqa: PLC0415

    return coin


def _face_site(root):
    """(parent, face set, coordinates) for the first SoBrepFaceSet under *root*, else Nones.

    The coordinates are the last SoCoordinate3 traversed before the face set
    (Part keeps them on the root, ahead of the display-mode switch).
    """
    coin = _coin()
    face_type = coin.SoType.fromName("SoBrepFaceSet")
    if face_type.isBad():
        return None, None, None
    search = coin.SoSearchAction()
    search.setType(face_type)
    search.setInterest(coin.SoSearchAction.FIRST)
    search.apply(root)
    path = search.getPath()
    if path is None or path.getLength() < 2:
        return None, None, None
    coords = None
    for level in range(path.getLength() - 1):
        node, below = path.getNode(level), path.getIndex(level + 1)
        if not node.isOfType(coin.SoGroup.getClassTypeId()):
            continue
        for at in range(below):
            child = node.getChild(at)
            if child.isOfType(coin.SoCoordinate3.getClassTypeId()):
                coords = child
    return path.getNodeFromTail(1), path.getTail(), coords


def _local_shape(obj):
    shape = obj.Shape.copy()
    import FoamApp  # noqa: PLC0415

    shape.Placement = FoamApp.Placement()
    return shape


def _drain(steps):
    """Run a step generator (`_face_vertex_steps`, `_row_steps`) to its end in this call; what it returns."""
    while True:
        try:
            next(steps)
        except StopIteration as stop:
            return stop.value


def _face_vertex_steps(face_set):
    """`face_vertices`, yielding after every `SLICE` triangles and vertices (BUG-2669)."""
    index = list(face_set.coordIndex.getValues())
    parts = list(face_set.partIndex.getValues())
    yield
    owners = {}
    triangle = pending = 0
    for face, count in enumerate(parts, 1):
        start, triangle = triangle, triangle + count
        for at in range(start, triangle, SLICE):
            end = min(at + SLICE, triangle)
            for t in range(at, end):
                for k in index[4 * t:4 * t + 3]:
                    owners[k] = face
            pending += end - at
            if pending >= SLICE:
                pending = 0
                yield
    by_face = {}
    items = list(owners.items())
    for at in range(0, len(items), SLICE):
        for k, face in items[at:at + SLICE]:
            by_face.setdefault(face, []).append(k)
        yield
    return {face: sorted(ks) for face, ks in by_face.items()}


def face_vertices(face_set):
    """{face index (1-based): sorted coordinate indices} from the face set's triangles."""
    return _drain(_face_vertex_steps(face_set))


class Site:
    """Where one object's map goes and what its vertices are: the face set, its coordinate count, the vertices of
    each face and their points (shape coordinates, as plain [x, y, z] lists, or [x, y, z, u, v] with the face
    parameters of the triangulation node behind the vertex, ready to send). Cheap to read: no curvature is
    evaluated here. One of a `MapRequest`'s reads.

    *points* may be a callable that builds them: they are only needed to send a read, so a site whose curvatures are
    kept (a capture or a display drawing them) never pays the per-vertex pass (BUG-2657: ~200 ms of the capture's
    owner-thread turn on the pavilion). So may *faces*. A callable may return a step generator: `steps` runs it a
    slice per event-loop turn (BUG-2669), reading the attribute runs it whole."""

    def __init__(self, obj, parent, face_set, count, faces, points, stamp, mesh=None):
        self.name, self.document = obj.Name, obj.Document.Name
        self.parent, self.face_set, self.count, self._faces, self._points = parent, face_set, count, faces, points
        self.stamp, self.mesh = stamp, mesh

    def current(self) -> bool:
        """Whether the object still has the mesh this site was made on. `parent`, `face_set` and the points read from
        the coordinate node have no reference of their own: over an event-loop turn they may be gone (BUG-5024)."""
        obj = _object(self.document, self.name)
        return obj is not None and _mesh_of(obj) == self.mesh

    def renewed(self):
        """The site of the mesh the object has now; ValueError when there is none."""
        from .i18n import tr  # noqa: PLC0415

        obj = _object(self.document, self.name)
        if obj is None:
            raise ValueError(tr("%s is not in the document") % self.name)
        where = site(obj)
        if where is None:
            raise ValueError(tr("Curvature Map: nothing was read"))
        return where

    def _built(self, name):
        value = getattr(self, name)
        if callable(value):
            value = value()
            if isinstance(value, types.GeneratorType):
                value = _drain(value)
            setattr(self, name, value)
        return value

    @property
    def faces(self) -> dict:
        return self._built("_faces")

    @property
    def points(self) -> dict:
        return self._built("_points")

    def steps(self):
        """BUG-2669: build what a read sends (faces, then points), yielding between bounded slices."""
        for name in ("_faces", "_points"):
            value = getattr(self, name)
            if callable(value):
                value = value()
                if isinstance(value, types.GeneratorType):
                    value = yield from value
                setattr(self, name, value)

    def principal(self):
        """The cached principal curvatures of this mesh, or None."""
        cached = _PRINCIPAL.get((self.document, self.name))
        return cached[1] if cached is not None and cached[0] == self.stamp else None

    def keep(self, principal):
        _PRINCIPAL[(self.document, self.name)] = (self.stamp, principal)

    def vertices(self) -> dict:
        """The ``vertices`` parameter of ``CAD.CURVATURE``: {face index as text: [[x, y, z(, u, v)], ...]}."""
        return {str(face): rows for face, rows in self.points.items()}

    def params(self) -> dict:
        return {"vertices": self.vertices()}

    def land(self, artifacts) -> bool:
        """Keep the curvatures a ``curvature_vertices`` artifact carries; False when there is none."""
        for item in artifacts:
            if getattr(item, "kind", "") == "curvature_vertices":
                self.keep(principal_of(item.payload["principal"]))
                return True
        return False


def _uv_nodes(face, ks):
    """The (u, v) of the triangulation nodes behind a face's view vertices *ks*, or None (BUG-2655).

    Part puts each face's triangulation nodes into the view coordinates in node order, so vertex k is node
    k - ks[0]. The worker checks every pair against its point (`curvature_map.UV_TOLERANCE`) and projects any that
    do not match, so a different triangulation costs time, never a wrong value.
    """
    try:
        nodes = face.getUVNodes()
    except Exception:  # noqa: BLE001 - a face with no triangulation: the worker projects
        return None
    if not nodes or ks[-1] - ks[0] >= len(nodes):
        return None
    base = ks[0]
    return [nodes[k - base] for k in ks]


def _object(document_name, name):
    import FoamApp  # noqa: PLC0415

    document = FoamApp.listDocuments().get(document_name)
    return document.getObject(name) if document is not None else None


def _mesh_of(obj):
    """What tells one state of the object's view mesh from the next: the shape, its coordinate node and the stamp Coin
    gives that node with every edit. None without a mesh."""
    root = getattr(getattr(obj, "ViewObject", None), "RootNode", None)
    coords = _face_site(root)[2] if root is not None else None
    return None if coords is None else (obj.Shape.hashCode(), int(coords.this), coords.getNodeId())


def site(obj):
    """The object's `Site` on its current view mesh, or None (no shape, no mesh, no faces)."""
    shape = getattr(obj, "Shape", None)
    root = getattr(getattr(obj, "ViewObject", None), "RootNode", None)
    if shape is None or root is None or shape.isNull():
        return None
    parent, face_set, coords = _face_site(root)
    if parent is None or coords is None:
        return None
    count_faces = shape.countSubElements("Face")
    if not count_faces:
        return None
    count = coords.point.getNum()
    stamp = (shape.hashCode(), count, face_set.coordIndex.getNum())
    key = (obj.Document.Name, obj.Name)
    kept = _FACES.get(key)

    def faces():   # BUG-2669: built when needed, once per mesh, a slice per step
        built = yield from _face_vertex_steps(face_set)
        _FACES[key] = (stamp, built)
        return built

    where = Site(obj, parent, face_set, count, kept[1] if kept is not None and kept[0] == stamp else faces, None,
                 stamp, (shape.hashCode(), int(coords.this), coords.getNodeId()))
    where._points = lambda: _row_steps(where, shape, coords, count_faces)
    return where


def _row_steps(where, shape, coords, count_faces):
    """A `Site`'s points ({face: [[x, y, z(, u, v)], ...]}), yielding after every `SLICE` vertices (BUG-2669)."""
    faces = where.faces
    # One pass over the SbVec3f values: indexing them per vertex again took ~40 s on the pavilion (r7 probe);
    # one getValue per vertex, unbound, is ~3x faster than three item reads (BUG-2657 r11: 18 ms against 52).
    value = _coin().SbVec3f.getValue
    vectors = coords.point.getValues()
    yield
    points = []
    for at in range(0, len(vectors), SLICE):
        points.extend([value(v) for v in vectors[at:at + SLICE]])
        yield
    shape_faces = shape.Faces
    found, pending = {}, 0
    for f, ks in faces.items():
        if f > count_faces:
            continue
        uv = _uv_nodes(shape_faces[f - 1], ks)
        found[f] = [list(points[k]) for k in ks] if uv is None else [
            [*points[k], u, v] for k, (u, v) in zip(ks, uv)]
        pending += len(ks)
        if pending >= SLICE:
            pending = 0
            yield
    return found


def principal_of(rows: dict) -> dict:
    """{face index: [(k1, k2) or None]} from a ``curvature_vertices`` artifact's ``principal`` (text keys)."""
    return {int(face): [None if k is None else (k[0], k[1]) for k in row] for face, row in rows.items()}


class Teeth:
    """One object's comb teeth (BUG-2656): read in a worker (``CAD.CURVATURE`` with ``teeth``) and kept per shape,
    edge list and tooth count; the display only scales them and builds the lines. One of a `MapRequest`'s reads."""

    def __init__(self, obj, edges, samples):
        self.name, self.document = obj.Name, obj.Document.Name
        self.edges = tuple(edges or ())
        self.samples = samples
        self.key = (obj.Shape.hashCode(), self.edges, samples)

    def kept(self):
        """{"edges": rows, "box": [...] or None} kept for this key, or None."""
        cached = _TEETH.get((self.document, self.name))
        return cached[1] if cached is not None and cached[0] == self.key else None

    def params(self) -> dict:
        return {"teeth": {"samples": self.samples, "edges": list(self.edges)}}

    def land(self, artifacts) -> bool:
        for item in artifacts:
            if getattr(item, "kind", "") == "curvature_teeth":
                _TEETH[(self.document, self.name)] = (self.key, {"edges": item.payload["edges"],
                                                                 "box": item.payload.get("box")})
                return True
        return False


def _shown(objects):
    """The objects a display draws on: a shape and a view root."""
    for obj in objects:
        shape = getattr(obj, "Shape", None)
        root = getattr(getattr(obj, "ViewObject", None), "RootNode", None)
        if shape is not None and root is not None and not shape.isNull():
            yield obj


def reads(objects, values=None, edges=None) -> list:
    """What a `CurvatureDisplay` of *objects* with *values* still has to read: a `Site` per object whose mesh has
    no kept curvatures, and with combs on a `Teeth` per object whose teeth are not kept. Empty: draw now.
    ValueError for bad options, before anything is read."""
    options = values_of.options(values)
    shown = list(_shown(objects))
    missing = [where for where in map(site, shown) if where is not None and where.principal() is None]
    if options["combs"]:
        missing += [teeth for teeth in (Teeth(obj, (edges or {}).get(obj.Name), options["comb_samples"])
                                        for obj in shown) if teeth.kept() is None]
    return missing


class MapRequest:
    """`Site` and `Teeth` reads in a worker (``CAD.CURVATURE``, one command per read), kept when they land
    (BUG-2653: read on the GUI thread the curvatures held it ~2 min on the pavilion's mesh; BUG-2656: the combs).

    A Receipt to an options card (``done``, ``result``, ``add_done_callback``, ``cancel``), so a commit that
    has to wait for it keeps the card open and finishes when it lands. ``ready(request)`` runs first, on the GUI
    thread, and returns the result the card reports (a failed read: a FAILED one naming the reason).

    BUG-2669: with *defer* (``defer(fn)`` runs *fn* on a later event-loop turn; by default a zero QTimer when the GUI
    invokes on its own thread) each read's vertices are built and sent a few slices per turn, `STEP_BUDGET_S` each,
    never in one turn (186-258 ms on the pavilion's capture). Without one, in the call, as before.
    """

    command_id = OPERATION

    def __init__(self, asks, ready, invoke=None, defer=None):
        self.asks = list(asks)
        self.done = False
        self.result = None
        self.outcome = ""
        self.detail = ""
        self.failure = ""
        self._ready = ready
        self._callbacks = []
        self._receipts = []
        self._left = set(range(len(self.asks)))
        if defer is None and invoke is None:   # the GUI's own invoke: sliced over event-loop turns (BUG-2669)
            defer = _event_loop_defer()
        if invoke is None:
            from .commands import invoke  # noqa: PLC0415 - GUI only; tests pass their own
        try:
            from .family_async import call  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat import path
            from family_async import call  # type: ignore[no-redef]  # noqa: PLC0415
        self._invoke, self._call = invoke, call
        if not self.asks:
            self._finish()
            return
        self._defer = defer
        if defer is None:
            for at in range(len(self.asks)):
                self._send(at)
        else:
            self._steps = self._sliced()
            defer(self._step)

    def _send(self, at):
        ask = self.asks[at]
        receipt = self._call(self._invoke, OPERATION, then=lambda result, at=at: self._landed(at, result),
                             target=ask.name, **ask.params())
        if receipt is None and at in self._left:   # no document: nothing will land
            self._landed(at, None)
        if hasattr(receipt, "cancel"):
            self._receipts.append(receipt)

    def _sliced(self):
        for at, ask in enumerate(self.asks):
            if hasattr(ask, "steps"):
                while not (yield from self._read(at)):
                    pass
            yield
            self._send(at)
            yield

    def _read(self, at):
        """The slices of one read; False when the object got another mesh on the way: the read starts over on that one,
        and fails when the object is gone (BUG-5024). Looked at once per event-loop turn: nothing changes within one."""
        ask = self.asks[at]
        slices, end = ask.steps(), object()
        while self._checked is ask or ask.current():
            self._checked = ask
            if next(slices, end) is end:
                return True
            yield
        self.asks[at] = ask.renewed()
        return False

    def _step(self):
        """One event-loop turn of the sliced reads (BUG-2669): steps for up to `STEP_BUDGET_S`, then the next turn."""
        if self.done:   # cancelled
            return
        self._checked = None   # the read known to be on its object's mesh in this turn
        end = time.perf_counter() + STEP_BUDGET_S
        try:
            next(self._steps)   # at least one step a turn
            while time.perf_counter() < end:
                next(self._steps)
        except StopIteration:
            return
        except Exception as exc:  # noqa: BLE001 - e.g. the document closed between turns: fail, never hang
            self.failure = self.failure or (str(exc) or type(exc).__name__)
            self._left = set()
            self._finish()
            return
        self._defer(self._step)

    def _landed(self, at, result):
        if self.done or at not in self._left:
            return
        self._left.discard(at)
        if not self.asks[at].land(getattr(result, "artifacts", ()) or ()):
            self.failure = self.failure or (getattr(result, "message", "") or "the worker returned no curvature")
        if not self._left:
            self._finish()

    def _finish(self):
        self.done = True
        self.outcome = "failed" if self.failure else "adopted"
        self.detail = self.failure
        try:
            self.result = self._ready(self)
        finally:
            callbacks, self._callbacks = self._callbacks, []
            for callback in callbacks:
                callback(self)

    def add_done_callback(self, callback):
        if self.done:
            callback(self)
        else:
            self._callbacks.append(callback)

    def cancel(self):
        """Esc, another tool or a closed card: the reads still running are cancelled; nothing is drawn."""
        if self.done:
            return
        for receipt in self._receipts:
            try:
                receipt.cancel()
            except Exception:  # noqa: BLE001 - one that already finished
                pass
        self.done, self.outcome, self._left = True, "cancelled", set()
        callbacks, self._callbacks = self._callbacks, []
        for callback in callbacks:
            callback(self)


def _event_loop_defer():
    """``defer(fn)``: a zero QTimer when a Qt application runs on this thread (the GUI), else None (no event loop:
    tests, FoamCADCmd), where `MapRequest` reads in the call."""
    try:
        from PySide import QtCore  # noqa: PLC0415
    except ImportError:
        return None
    app = QtCore.QCoreApplication.instance()
    if app is None or QtCore.QThread.currentThread() != app.thread():
        return None
    return lambda fn: QtCore.QTimer.singleShot(0, fn)


class CurvatureDisplay:
    """One curvature map (and optional combs) on a set of objects; `remove` undoes it."""

    def __init__(self, objects, values=None, edges=None):
        """*edges*: {object name: [edge index (1-based)]} to comb; default every edge.

        Draws only what is kept: each object's colours from the principal curvatures kept for its current mesh,
        its combs from the teeth kept for its edges. Nothing is read here: callers read what `reads` lists in a
        worker first (`MapRequest`; BUG-2653, 2656, 2657), and an object with nothing kept is left undrawn."""
        self.options = values_of.options(values)
        self.objects = []
        self.range = None
        self.comb_scale = None
        self.max_curvature = None
        self._maps = []   # (parent, node)
        self._map_of = {}  # object name -> (parent, node) of its map
        self._combs = []  # (root, node)
        self._requests = {}  # object name -> MapRequest for a rebuilt mesh
        self._removed = False
        pending = []
        for obj in objects:
            shape = getattr(obj, "Shape", None)
            root = getattr(getattr(obj, "ViewObject", None), "RootNode", None)
            if shape is None or root is None or shape.isNull():
                continue
            site = self._sample(obj, root)
            if site is not None:
                pending.append((obj.Name,) + site)
            self.objects.append(obj.Name)
        everything = [v for *_rest, found in pending for row in found.values() for v in row]
        self.range = self.options["range"] or values_of.auto_range(everything)
        for name, parent, face_set, count, faces, found in pending:
            self._place(name, parent, face_set, count, faces, found)
        if self.options["combs"]:
            self._add_combs(objects, edges)

    def _sample(self, obj, root):
        """(parent, face set, vertex count, face vertices, values) of the object's current mesh, or None."""
        where = site(obj)
        if where is None:
            return None
        principal = where.principal()
        if principal is None:  # not read yet: never read here, on the GUI thread (BUG-2653)
            return None
        name = self.options["quantity"]
        found = {face: [values_of.quantity(k, name) for k in row] for face, row in principal.items()}
        return where.parent, where.face_set, where.count, where.faces, found

    def _place(self, name, parent, face_set, count, faces, found):
        node = self._map_node(face_set, count, faces, found)
        parent.insertChild(node, parent.findChild(face_set) + 1)
        _ds.hold(parent)  # BUG-2576: a path node carries no reference of its own; `remove` lets go
        self._maps.append((parent, node))
        self._map_of[name] = (parent, node)

    def mesh_rebuilt(self, obj) -> bool:
        """The view provider swapped in a new mesh for the object (PLAN-019 P4): colour its new vertices.

        The map holds one colour per vertex of the mesh it was made for, so it is made again on the new mesh with
        the range the display already has. The comb follows the shape's edges, not the mesh, and stays.
        """
        if obj.Name not in self.objects or _fh.mesh_stale(getattr(obj, "ViewObject", None)):
            return False
        old = self._map_of.pop(obj.Name, None)
        if old is not None:
            if old in self._maps:
                self._maps.remove(old)
            at = old[0].findChild(old[1])
            if at >= 0:
                old[0].removeChild(at)
            _ds.release(old[0])
        where = site(obj)
        if where is None:
            return False
        if where.principal() is None:
            # BUG-2653: a new mesh has new vertices; their curvatures are read in a worker and the map is placed
            # when they land, never read here on the GUI thread.
            request = self._requests.pop(obj.Name, None)
            if request is not None:
                request.cancel()
            request = MapRequest([where], lambda done, obj=obj: self._rebuilt_read(obj, done))
            if not request.done:  # read in that call when no scheduler runs it
                self._requests[obj.Name] = request
            return True
        self._place(obj.Name, *self._sample(obj, None))
        return True

    def _rebuilt_read(self, obj, request):
        """A worker read for a rebuilt mesh ended: place the map if this display still wants it."""
        if self._requests.get(obj.Name) is request:
            del self._requests[obj.Name]
        if request.failure or self._removed or obj.Name in self._map_of:
            return None
        try:
            where = site(obj)
            if where is None or where.principal() is None:  # swapped again: that mesh's own read places it
                return None
            found = self._sample(obj, None)
        except Exception:  # noqa: BLE001 - the object was deleted while the read ran
            return None
        if found is not None:
            self._place(obj.Name, *found)
        return None

    def _map_node(self, face_set, count, faces, found):
        coin = _coin()
        colours = [values_of.NO_VALUE] * count
        for face, ks in faces.items():
            for k, value in zip(ks, found.get(face, ())):
                colours[k] = values_of.colour(value, *self.range)
        node = coin.SoSeparator()
        node.setName("FoamCADCurvatureMap")
        style = coin.SoPickStyle()
        style.style = coin.SoPickStyle.UNPICKABLE
        depth = coin.SoDepthBuffer()
        depth.function = coin.SoDepthBuffer.LEQUAL
        # The base face set draws through the VBO path, whose depth is not bit-identical to this node's on every
        # driver: pull the overlay a little towards the eye so it is never hidden by the surface it paints.
        offset = coin.SoPolygonOffset()
        offset.factor = -1.0
        offset.units = -1.0
        offset.styles = coin.SoPolygonOffset.FILLED
        offset.on = True
        material = coin.SoMaterial()
        # Plain (r, g, b) tuples: an SbColor per vertex took ~70 ms of the capture's turn on the pavilion (BUG-2657).
        material.diffuseColor.setValues(0, count, colours)
        material.transparency = 0.0
        binding = coin.SoMaterialBinding()
        binding.value = coin.SoMaterialBinding.PER_VERTEX_INDEXED
        faces_node = coin.SoIndexedFaceSet()
        faces_node.coordIndex.connectFrom(face_set.coordIndex)
        for child in (style, depth, offset, material, binding, faces_node):
            node.addChild(child)
        return node

    def _add_combs(self, objects, edges):
        coin = _coin()
        chosen, boxes = [], []
        for obj in objects:
            if obj.Name not in self.objects:
                continue
            kept = Teeth(obj, (edges or {}).get(obj.Name), self.options["comb_samples"]).kept()
            if kept is None or not kept["edges"]:  # not read yet (BUG-2656: never read here) or no edges
                continue
            chosen.append((obj, kept["edges"]))
            if kept["box"] is not None:
                boxes.append(kept["box"])
        if not chosen:
            return
        extent = 0.0
        if boxes:
            low = [min(box[i] for box in boxes) for i in range(3)]
            high = [max(box[i + 3] for box in boxes) for i in range(3)]
            extent = sum((h - lo) ** 2 for lo, h in zip(low, high)) ** 0.5
        drawn = values_of.comb_lines([row for _obj, rows in chosen for row in rows], extent,
                                     self.options["comb_scale"])
        self.comb_scale, self.max_curvature = drawn["scale"], drawn["max_curvature"]
        teeth = iter(drawn["edges"])
        for obj, row in chosen:
            points, counts = [], []
            for _edge in row:
                pairs = next(teeth)
                for base, tip in pairs:
                    points += [base, tip]
                    counts.append(2)
                points += [tip for _base, tip in pairs]
                counts.append(len(pairs))
            node = coin.SoAnnotation()
            node.setName("FoamCADCurvatureComb")
            style = coin.SoPickStyle()
            style.style = coin.SoPickStyle.UNPICKABLE
            light = coin.SoLightModel()
            light.model = coin.SoLightModel.BASE_COLOR
            colour = coin.SoBaseColor()
            colour.rgb = coin.SbColor(*COMB_COLOUR)
            line = coin.SoDrawStyle()
            line.lineWidth = 1.5
            binding = coin.SoMaterialBinding()
            binding.value = coin.SoMaterialBinding.OVERALL
            coords = coin.SoCoordinate3()
            coords.point.setValues(0, len(points), [coin.SbVec3f(*p) for p in points])
            lines = coin.SoLineSet()
            lines.numVertices.setValues(0, len(counts), counts)
            for child in (style, light, colour, line, binding, coords, lines):
                node.addChild(child)
            root = obj.ViewObject.RootNode
            root.addChild(node)
            self._combs.append((_ds.hold(root), node))

    def remove(self):
        self._removed = True
        requests, self._requests = list(getattr(self, "_requests", {}).values()), {}
        for request in requests:
            request.cancel()
        for parent, node in self._maps + self._combs:
            at = parent.findChild(node)
            if at >= 0:
                parent.removeChild(at)
            _ds.release(parent)
        self._maps, self._combs = [], []
        self._map_of = {}
        self._parked = []

    def detach(self):
        """Take the overlays out of the scene; `attach` puts them back."""
        self._parked = [(parent, node, parent.findChild(node)) for parent, node in self._maps + self._combs]
        for parent, node, at in self._parked:
            if at >= 0:
                parent.removeChild(at)

    def attach(self):
        for parent, node, at in getattr(self, "_parked", ()):
            if at >= 0 and parent.findChild(node) < 0:
                parent.insertChild(node, min(at, parent.getNumChildren()))
        self._parked = []

    def legend(self) -> str:
        low, high = self.range
        names = {"mean": "Mean", "gaussian": "Gaussian", "max": "Max principal", "min": "Min principal"}
        unit = "1/mm²" if self.options["quantity"] == "gaussian" else "1/mm"
        text = "%s curvature: blue %.4g, green %.4g, red %.4g %s (convex positive; grey = undefined)" % (
            names[self.options["quantity"]], low, (low + high) / 2.0, high, unit)
        if self.comb_scale is not None:
            text += "; comb %.4g mm per 1/mm, peak %.4g 1/mm" % (self.comb_scale, self.max_curvature)
        return text


def shape_objects(document, names=None):
    """Visible-shape objects of *document* (named ones only, if given)."""
    objects = []
    for obj in document.Objects:
        if names is not None and obj.Name not in names:
            continue
        shape = getattr(obj, "Shape", None)
        view_object = getattr(obj, "ViewObject", None)
        if shape is None or view_object is None or shape.isNull() or not view_object.Visibility:
            continue
        if getattr(view_object, "RootNode", None) is not None:
            objects.append(obj)
    return objects


def active(document_name: str) -> bool:
    return document_name in _ACTIVE


def show(document, objects, values=None, edges=None) -> CurvatureDisplay:
    """Replace this document's kept curvature display with a new one.

    BUG-3761: the zebra shader sits in front of the same face sets and hides the colours, so a kept zebra
    display of the document is taken off first; one surface analysis display shows at a time."""
    clear(document.Name)
    try:
        from . import zebra as _zebra
    except ImportError:  # pragma: no cover - flat import path
        import zebra as _zebra  # type: ignore[no-redef]
    _zebra.clear(document.Name)
    display = CurvatureDisplay(objects, values, edges)
    _ACTIVE[document.Name] = display
    _fh.watch_mesh_objects(("curvature_map", document.Name), document.Name, display.mesh_rebuilt)
    return display


def kept(document_name: str):
    return _ACTIVE.get(document_name)


def clear(document_name: str) -> bool:
    follow_model.unwatch(("curvature_map", document_name))  # also a repeat that has not drawn yet
    display = _ACTIVE.pop(document_name, None)
    if display is None:
        return False
    _fh.unwatch_mesh(("curvature_map", document_name))
    display.remove()
    return True
