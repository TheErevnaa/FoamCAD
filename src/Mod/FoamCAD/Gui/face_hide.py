"""Hidden faces in the 3D view: the scene-graph half of CAD.VISIBILITY.FACES.

Gate G-FH measured that taking a face's triangles out of the view provider's
``SoBrepFaceSet`` (and the segments of the edges that bound only hidden faces out
of its ``SoBrepEdgeSet``) hides the face exactly: the render equals a render of
the body with the faces removed, and neither a ray pick nor a real click finds
it, because picking and drawing share that geometry. Nothing is rejected after
the fact. A box or lasso, which select from the B-Rep, can still add a hidden
face, so a selection observer removes it again.

The stored state is ``FoamCADHiddenFaces`` (see ``foamcad.cad.face_visibility``).
This module only mirrors it into the view: on a change of the property, on a new
shape (the view provider rebuilds its nodes), after undo/redo and after a
document is opened. It never edits the model, except to clear hidden faces whose
body changed topology, and it says so in the status bar and report view.
"""

from __future__ import annotations

from contextlib import contextmanager

from foamcad.cad import face_visibility as hidden

try:
    from .coalesce import BurstCache
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from coalesce import BurstCache  # type: ignore[no-redef]

_INSTANCE = None
_SELECTION = None
#: BUG-3053: whether the Gui document observer is connected, and whether a re-check is queued.
_GUI_CONNECTED = [False]
_SYNC_QUEUED = [False]
_RETRIES = 6
#: Documents FoamCAD makes without a view (``isolated_facade``, the scoped copy of a background preview).
_HIDDEN_DOCUMENTS = ("FoamCADPreview",)
#: BUG-4618: objects that draw another object's scene nodes (face_focus.is_link, BUG-2602)
_LINK_TYPES = ("App::Link", "App::LinkElement")


#: PLAN-019 P4: the Part view provider builds its mesh off the GUI thread and swaps it in one turn. It then raises the
#: hidden view property ``MeshGeneration`` and, while a build is pending, holds ``MeshStale`` true (the old mesh is
#: still drawn, with the new shape's names around it). A node edit made while stale is overwritten by the swap, so
#: the overlays wait for ``MeshGeneration`` instead. Without the C++ side (an older build) neither property exists:
#: nothing is ever stale and every rebuild is synchronous, as before.
_MESH_LISTENERS = {}  # key -> callback(document name, object name), called once the swap has happened


def mesh_stale(vobj) -> bool:
    """True while *vobj*'s mesh is being rebuilt, so its scene nodes must not be edited."""
    try:
        return bool(getattr(vobj, "MeshStale", False))
    except Exception:  # a view provider going away
        return False


def watch_mesh(key, callback) -> None:
    """Call ``callback(document name, object name)`` after any view provider swaps in a new mesh, until `unwatch_mesh`."""
    _MESH_LISTENERS[key] = callback
    _request_sync()


def unwatch_mesh(key) -> None:
    _MESH_LISTENERS.pop(key, None)
    _request_sync()


def gui_observer_wanted(saved, listeners) -> bool:
    """BUG-3053: the Gui document observer is connected only while it has work: faces are hidden in some view
    (``saved``) or an overlay waits for mesh swaps (``listeners``).

    The core's Python Gui observer (DocumentObserverPython::slotChangedObject) asks every changed view provider for
    its Python object, also while the view provider is still being constructed; the base class's wrapper made then
    is kept for good, so every Part view object read ``Gui.ViewProviderGeometryObject`` and had no DiffuseColor
    (BIM's ArchWall raised AttributeError on every update). Without a connected observer the wrapper is made after
    construction, as PartGui.ViewProviderPartExt."""
    return bool(saved) or bool(listeners)


def _request_sync() -> None:
    """Connect or disconnect the Gui observer on the next event-loop turn (never inside a signal)."""
    if _INSTANCE is None or _SYNC_QUEUED[0]:
        return
    _SYNC_QUEUED[0] = True
    _next_turn(_sync_gui_observer)


def _sync_gui_observer() -> None:  # pragma: no cover - application integration
    _SYNC_QUEUED[0] = False
    view = _INSTANCE
    if view is None:
        return
    import FoamGui  # noqa: PLC0415

    want = gui_observer_wanted(view._saved, _MESH_LISTENERS)
    if want and not _GUI_CONNECTED[0]:
        FoamGui.addDocumentObserver(view.gui_observer)
        _GUI_CONNECTED[0] = True
    elif not want and _GUI_CONNECTED[0]:
        FoamGui.removeDocumentObserver(view.gui_observer)
        _GUI_CONNECTED[0] = False


def watch_mesh_objects(key, document_name, callback) -> None:
    """`watch_mesh` for one document: ``callback(object)`` with the document object whose mesh was swapped."""

    def relay(swapped_document, object_name):
        if swapped_document != document_name:
            return
        import FoamApp  # noqa: PLC0415

        document = FoamApp.listDocuments().get(document_name)
        obj = document.getObject(object_name) if document is not None else None
        if obj is not None:
            callback(obj)

    watch_mesh(key, relay)


def _mesh_rebuilt(document_name, object_name) -> None:
    for key, callback in list(_MESH_LISTENERS.items()):
        try:
            callback(document_name, object_name)
        except Exception as exc:  # one overlay failing must not stop the others
            try:
                import FoamApp  # noqa: PLC0415

                FoamApp.Console.PrintWarning("[FoamCAD] overlay %s could not follow a mesh rebuild: %s\n" % (key, exc))
            except Exception:
                pass


def _field(node, name) -> list:
    field = node.getField(name)
    return [field[i] for i in range(field.getNum())]


def _put(node, name, values) -> None:
    field = node.getField(name)
    field.setNum(len(values))
    if values:
        field.setValues(0, len(values), values)


def _nodes(vobj, type_name) -> list:
    from pivy import coin  # noqa: PLC0415

    action = coin.SoSearchAction()
    action.setType(coin.SoType.fromName(type_name))
    action.setInterest(coin.SoSearchAction.ALL)
    action.setSearchingAll(True)
    action.apply(vobj.RootNode)
    found = {}
    paths = action.getPaths()
    for i in range(paths.getLength()):
        node = paths[i].getTail()
        found[node.getNodeId()] = node  # a shared node is met on every path (the id is a change stamp: only for this search)
    return list(found.values())


class FaceHideView:
    """Applies hidden faces to the view providers, remembering what each node held before."""

    def __init__(self, defer=None, notify=None):
        self.defer = defer or (lambda fn: fn())
        self.notify = notify or (lambda text: None)
        self._saved = {}  # (document, object, node id) -> (pristine, hidden) per field group
        self._pending = set()

    def forget_document(self, name) -> None:
        """A closed document's saved node state and pending runs go with it (BUG-1482)."""
        self._saved = {key: value for key, value in self._saved.items() if key[0] != name}
        self._pending = {key for key in self._pending if key[0] != name}
        _request_sync()

    def schedule(self, obj, attempt=0) -> None:
        key = (obj.Document.Name, obj.Name)
        if attempt == 0:
            if key in self._pending:
                return
            self._pending.add(key)
        self.defer(lambda: self._run(key, attempt))

    def _run(self, key, attempt) -> None:
        import FoamApp  # noqa: PLC0415

        doc = FoamApp.listDocuments().get(key[0])
        obj = doc.getObject(key[1]) if doc is not None else None
        if obj is None:
            self._pending.discard(key)
            self._forget(key)
            return
        try:
            done = self.apply(obj)
        except Exception as exc:  # a failed mirror must never break a recompute or an undo
            FoamApp.Console.PrintWarning("[FoamCAD] hidden faces of %s could not be shown in the view: %s\n"
                                         % (obj.Name, exc))
            done = True
        if not done and attempt < _RETRIES:  # the view provider is not built yet (document still opening)
            self.defer_later(lambda: self._run(key, attempt + 1))
            return
        self._pending.discard(key)

    def defer_later(self, fn) -> None:
        from PySide import QtCore  # noqa: PLC0415

        QtCore.QTimer.singleShot(100, fn)

    def tracks(self, obj) -> bool:
        key = (obj.Document.Name, obj.Name)
        return any(k[:2] == key for k in self._saved)

    def _forget(self, key) -> None:
        for saved in [k for k in self._saved if k[:2] == key]:
            del self._saved[saved]
        _request_sync()

    def apply(self, obj) -> bool:
        """Mirror *obj*'s stored hidden faces into its view provider. False means try again later."""
        if getattr(obj, "TypeId", "") in _LINK_TYPES:
            return True  # BUG-4618: a link draws its source's nodes, shared with every occurrence: never edit them
        vobj = getattr(obj, "ViewObject", None)
        if vobj is None or getattr(vobj, "RootNode", None) is None:
            return False
        if mesh_stale(vobj):
            return True  # the swap overwrites the nodes; MeshGeneration brings us back once it has happened
        cleared = hidden.reconcile(obj)
        if cleared:
            from .i18n import tr  # noqa: PLC0415

            self.notify(tr("Hidden faces {faces} of {name} are shown again: they could not be found after the edit.")
                        .format(faces=", ".join("Face%d" % n for n in cleared), name=obj.Label))
        faces = hidden.hidden_faces(obj)
        face_sets = _nodes(vobj, "SoBrepFaceSet")
        edge_sets = _nodes(vobj, "SoBrepEdgeSet")
        if not face_sets and not edge_sets:
            return False
        key = (obj.Document.Name, obj.Name)
        edges = hidden.hidden_only_edges(obj.Shape, faces) if faces else []
        seen = set()
        # nodes are told apart by their place in the search, never by getNodeId(): Coin changes that on every edit
        for position, node in enumerate(face_sets):
            seen.add(self._face_set(key, position, node, faces, len(obj.Shape.Faces)))
        for position, node in enumerate(edge_sets):
            seen.add(self._edge_set(key, position, node, edges, faces))
        for stale in [k for k in self._saved if k[:2] == key and k not in seen]:
            del self._saved[stale]  # nodes the view provider has replaced
        _request_sync()
        return True

    def _face_set(self, key, position, node, faces, face_count):
        slot = key + (("F", position),)
        current = (_field(node, "coordIndex"), _field(node, "partIndex"))
        saved = self._saved.get(slot)
        # still our edit: the original is what we kept; anything else is the original (a rebuilt node)
        pristine = saved["pristine"] if saved is not None and current == saved["hidden"] else current
        if len(pristine[1]) != face_count:
            return slot  # not this object's per-face geometry
        if not faces:
            if pristine != current:
                _put(node, "coordIndex", pristine[0])
                _put(node, "partIndex", pristine[1])
            self._saved.pop(slot, None)
            return slot
        edited = hidden.drop_faces(pristine[0], pristine[1], set(faces))
        if edited != current:
            _put(node, "coordIndex", edited[0])
            _put(node, "partIndex", edited[1])
        self._saved[slot] = {"pristine": pristine, "hidden": edited}
        return slot

    def _edge_set(self, key, position, node, edges, faces):
        slot = key + (("E", position),)
        current = _field(node, "coordIndex")
        saved = self._saved.get(slot)
        pristine = saved["pristine"] if saved is not None and current == saved["hidden"] else current
        if not faces:
            if pristine != current:
                _put(node, "coordIndex", pristine)
            self._saved.pop(slot, None)
            return slot
        edited = hidden.drop_edges(pristine, set(edges))
        if edited != current:
            _put(node, "coordIndex", edited)
        self._saved[slot] = {"pristine": pristine, "hidden": edited}
        return slot


class _Observer:
    """Document observer: keeps the view in step with the stored hidden faces."""

    def __init__(self, view):
        self.view = view
        self._drawn = set()

    def _flush(self):
        """F-10-17: a shape the view provider drew at once, without its mesh job, raises no ``MeshGeneration``."""
        import FoamApp  # noqa: PLC0415

        drawn, self._drawn = self._drawn, set()
        for document_name, name in drawn:
            document = FoamApp.listDocuments().get(document_name)
            obj = document.getObject(name) if document is not None else None
            if obj is not None and not mesh_stale(getattr(obj, "ViewObject", None)):  # stale: the job will tell
                if self._has_state(obj):
                    self.view.apply(obj)  # BUG-1301: hidden faces before any overlay
                _mesh_rebuilt(document_name, name)

    @staticmethod
    def _inert(obj) -> bool:
        """True for an object whose view cannot be touched now (BUG-1651).

        A preview clone is a hidden document (no view provider, no nodes): ``apply`` could only report "not ready"
        and retry six times, and the 400-object copy of every preview fired this observer ~16,000 times (1 s). A
        document that is still being read is swept once when it finishes (``slotFinishRestoreDocument``), so its
        per-property signals (16,645 for 400 boxes) need not each be looked at.
        """
        document = obj.Document
        return document.Name.startswith(_HIDDEN_DOCUMENTS) or bool(getattr(document, "Restoring", False))

    def _has_state(self, obj) -> bool:
        """The body carries hidden faces, or the view still shows some (an undo removed the property)."""
        return hasattr(obj, hidden.HIDDEN_FACES_PROPERTY) or self.view.tracks(obj)

    def slotChangedObject(self, obj, prop):
        # the stored faces, a new shape, or an appearance edit (which rebuilds the face set's arrays)
        if not (prop == "Shape" or prop.startswith("FoamCAD")):
            return
        try:  # an object being deleted (a document closing) can no longer be read
            if prop == "Shape" and _MESH_LISTENERS and not self._inert(obj):
                key = (obj.Document.Name, obj.Name)
                if not self._drawn:
                    self.view.defer(self._flush)
                self._drawn.add(key)
            if not self._inert(obj) and self._has_state(obj):
                self.view.schedule(obj)
        except Exception:
            return

    def slotCreatedObject(self, obj):
        try:
            if not self._inert(obj) and self._has_state(obj):
                self.view.schedule(obj)
        except Exception:
            return

    def _sweep(self, doc):
        if doc.Name.startswith(_HIDDEN_DOCUMENTS):
            return
        for obj in getattr(doc, "Objects", ()):
            try:
                if self._has_state(obj):
                    self.view.schedule(obj)
            except Exception:
                continue

    slotUndoDocument = _sweep
    slotRedoDocument = _sweep
    slotFinishRestoreDocument = _sweep

    def slotCreatedDocument(self, doc):  # noqa: N802 - FoamCAD observer slot name
        # BUG-4164: Python observers never get slotFinishRestoreDocument (NEW-1), so an opened file's hidden faces
        # showed in the view; sweep once the document is no longer being read, as scene_fx does (BUG-4050)
        name = getattr(doc, "Name", "")
        if name.startswith(_HIDDEN_DOCUMENTS):
            return

        def read():
            from .scene_fx import nodes  # noqa: PLC0415

            nodes.when_read(name, self._sweep)

        self.view.defer(read)

    def slotDeletedDocument(self, doc):  # noqa: N802 - FoamCAD observer slot name
        self.view.forget_document(getattr(doc, "Name", ""))  # BUG-1482


#: View provider properties whose change makes the Part view provider rebuild its nodes.
_VIEW_PROPERTIES = ("ShapeAppearance", "DiffuseColor", "ShapeColor", "Transparency", "LineColor", "LineWidth",
                    "DisplayMode", "Lighting", "MeshGeneration")


class _GuiObserver:
    """Gui document observer: a native appearance edit also rebuilds the nodes, so mirror again."""

    def __init__(self, observer):
        self.observer = observer
        self._queued = []

    def slotChangedObject(self, vobj, prop):
        # BUG-1823: never read ``vobj.Object`` inside the signal. A view provider that is still being built or
        # whose object is being removed (the hidden preview document of every tool preview, a document closing)
        # has no valid object pointer there: ``Object`` faulted (2060 first-chance access violations in the
        # fault logs, every one at this line) and the wrapper it builds from a stale pointer writes into freed
        # memory -- the heap corruption behind "unknown opcode" and the 0xC0000374 dumps. Queue the view provider
        # and read it once the signal has returned: a deleted one is then an invalid wrapper (ReferenceError).
        if prop not in _VIEW_PROPERTIES:
            return
        first = not self._queued
        self._queued.append((vobj, prop))
        if first:
            self.observer.view.defer(self._flush)

    def _flush(self):
        queued, self._queued = self._queued, []
        seen = set()
        for vobj, prop in queued:
            if (id(vobj), prop == "MeshGeneration") in seen:
                continue
            seen.add((id(vobj), prop == "MeshGeneration"))
            try:
                obj = vobj.Object
                has_state = self.observer._has_state(obj)
                if prop == "MeshGeneration" and has_state and _MESH_LISTENERS:
                    # BUG-1301: hidden faces go back into the fresh nodes before any overlay (face focus) snapshots
                    # them as 'pristine'; otherwise leaving the overlay would bring the hidden faces back.
                    self.observer.view.apply(obj)
                if has_state:
                    self.observer.view.schedule(obj)
                if prop == "MeshGeneration" and _MESH_LISTENERS:
                    _mesh_rebuilt(obj.Document.Name, obj.Name)
            except Exception:  # the view provider went away before the flush
                continue


class _HiddenFaceFilter:
    """Selection observer: a box or lasso reads the B-Rep, so it can add a hidden face. Remove it again."""

    def __init__(self, schedule=None):
        self._removing = False
        # BUG-3163: an object's hidden faces are read once per burst of native adds, not once per add
        self._hidden = BurstCache(schedule or _next_turn)

    @staticmethod
    def _hidden_of(doc, obj) -> frozenset:
        import FoamApp  # noqa: PLC0415

        document = FoamApp.getDocument(doc) if doc else None
        target = document.getObject(obj) if document is not None else None
        return frozenset(hidden.hidden_faces(target)) if target is not None else frozenset()

    def addSelection(self, doc, obj, sub, pnt=None):
        if self._removing or not sub.startswith("Face") or not sub[4:].isdigit():
            return
        import FoamGui  # noqa: PLC0415

        if int(sub[4:]) not in self._hidden.get((doc, obj), lambda: self._hidden_of(doc, obj)):
            return
        self._removing = True
        try:
            FoamGui.Selection.removeSelection(doc, obj, sub)
        finally:
            self._removing = False


def hidden_face_names(obj) -> set:
    """``{"Face2", ...}``: the faces of *obj* that are hidden, for code that offers faces to pick."""
    return {"Face%d" % n for n in hidden.hidden_faces(obj)}


def _status(text) -> None:  # pragma: no cover - application integration
    import FoamApp  # noqa: PLC0415

    FoamApp.Console.PrintMessage("[FoamCAD] %s\n" % text)
    try:
        from .statusbar import say  # noqa: PLC0415

        say(text, 8000)
    except Exception:
        pass


def _next_turn(fn) -> None:  # pragma: no cover - application integration
    from PySide import QtCore  # noqa: PLC0415

    QtCore.QTimer.singleShot(0, fn)


def install():  # pragma: no cover - application integration
    """Start mirroring hidden faces into the view (idempotent). Returns the view applier."""
    global _INSTANCE, _SELECTION
    if _INSTANCE is not None:
        return _INSTANCE
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415
    from PySide import QtCore  # noqa: PLC0415

    view = FaceHideView(defer=lambda fn: QtCore.QTimer.singleShot(0, fn), notify=_status)
    observer = _Observer(view)
    FoamApp.addDocumentObserver(observer)
    view.gui_observer = _GuiObserver(observer)  # connected only while it has work (BUG-3053)
    _SELECTION = _HiddenFaceFilter()
    FoamGui.Selection.addObserver(_SELECTION)
    view.observer = observer
    _INSTANCE = view
    _request_sync()
    observer.sweep_all = lambda: [observer._sweep(d) for d in FoamApp.listDocuments().values()]
    observer.sweep_all()  # documents already open
    from foamcad.facade.preview import COPY_QUIET  # noqa: PLC0415
    if _detached_for_copy not in COPY_QUIET:
        COPY_QUIET.append(_detached_for_copy)
    return view


@contextmanager
def _detached_for_copy():  # pragma: no cover - application integration
    """BUG-3504: off while a preview clone is copied; it never acts on the hidden clone (`_Observer._inert`), and
    the dispatch of the copy's ~8,000 property signals to it cost ~115 ms of every 400-object clone."""
    import FoamApp  # noqa: PLC0415

    view = _INSTANCE
    if view is None:
        yield
        return
    FoamApp.removeDocumentObserver(view.observer)
    try:
        yield
    finally:
        FoamApp.addDocumentObserver(view.observer)


def uninstall():  # pragma: no cover - for the live checks
    global _INSTANCE, _SELECTION
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    from foamcad.facade.preview import COPY_QUIET  # noqa: PLC0415
    if _detached_for_copy in COPY_QUIET:
        COPY_QUIET.remove(_detached_for_copy)
    if _INSTANCE is not None:
        FoamApp.removeDocumentObserver(_INSTANCE.observer)
        if _GUI_CONNECTED[0]:
            FoamGui.removeDocumentObserver(_INSTANCE.gui_observer)
            _GUI_CONNECTED[0] = False
        FoamGui.Selection.removeObserver(_SELECTION)
    _INSTANCE = _SELECTION = None
