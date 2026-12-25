# SPDX-License-Identifier: LGPL-2.1-or-later
"""What the view shows about the model never outlives the shape it was read from (F-10-6, F-10-8, F-10-14).

`watch` calls back, once per event-loop turn, when bodies changed their shape or place, by whatever edit, undo or
redo. `follow` is for a display of values (a colour map, a clearance line): it goes off with the first change, and for
a small model the analysis runs again; for a large one a message says that it is out of date.
"""

from __future__ import annotations

try:
    from . import face_hide
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import face_hide  # type: ignore[no-redef]
    from i18n import tr  # type: ignore[no-redef]

#: An analysis of bodies with more faces than this together is not repeated unasked: edits must stay quick.
FACE_LIMIT = 200
#: How long the model must be unchanged before an analysis runs again (ms).
QUIET_MS = 300

_PROPERTIES = ("Shape", "Mesh", "Placement", "LinkPlacement", "LinkedObject", "Visibility")
_WATCHES: dict = {}  # key -> [document name, callback, body names or None, place, their state]
_RUNS: dict = {}  # key -> the token of the analysis that waits or runs again
_CHANGED: set = set()  # document names since the last turn
_OBSERVER = [None]


def _app():
    import FoamApp  # noqa: PLC0415 - the displays are imported by plain CPython tests

    return FoamApp


def _document(name):
    return _app().listDocuments().get(name)


def _place(obj):
    if hasattr(obj, "getGlobalPlacement"):
        return obj.getGlobalPlacement()
    from foamcad.cad.partdesign import container_frame  # noqa: PLC0415 - BUG-5125: a component (an App::Link)

    return container_frame(obj).multiply(getattr(obj, "Placement", None) or _app().Placement())


def state(document_name, names, place=True) -> tuple:
    """(shape, mesh, place) of each body, to compare with `_same`; None for one that is gone. *place*: False for
    values that move along with the body."""
    document = _document(document_name)
    out = []
    for name in names:
        obj = document.getObject(name) if document is not None else None
        shape, mesh = getattr(obj, "Shape", None), getattr(obj, "Mesh", None)
        if (shape is None or shape.isNull()) and mesh is None:
            out.append(None)
            continue
        where = _place(obj).toMatrix().A if place else ()
        out.append((shape, mesh and (mesh.CountPoints, mesh.CountFacets, mesh.Area), where))
    return tuple(out)


def _same(before, now) -> bool:
    return len(before) == len(now) and all(
        a is b if a is None or b is None else (a[0] is b[0] or a[0].isPartner(b[0])) and a[1] == b[1]
        and all(abs(p - q) < 1e-9 for p, q in zip(a[2], b[2])) for a, b in zip(before, now))


def watch(key, document_name, callback, names=None, since=None, place=True) -> None:
    """Call *callback* after a change of the bodies *names* (None: of anything shown) of a document, until `unwatch`.
    *since*: the `state` the display was read from, when that was some time ago."""
    _RUNS.pop(key, None)
    before = None if names is None else since or state(document_name, names, place)
    _WATCHES[key] = [document_name, callback, names, place, before]
    if _OBSERVER[0] is None:
        _OBSERVER[0] = _Observer()
        _app().addDocumentObserver(_OBSERVER[0])
    if since is not None:
        _changed(document_name)


def unwatch(key) -> None:
    _RUNS.pop(key, None)
    _WATCHES.pop(key, None)
    if not _WATCHES and _OBSERVER[0] is not None:
        _app().removeDocumentObserver(_OBSERVER[0])
        _OBSERVER[0] = None


def follow(key, title, document_name, names, clear, again=None, since=None, place=True) -> None:
    """A display titled *title* shows values of the bodies *names*. After a change ``clear()`` takes it off, then
    ``again(wanted)`` repeats the analysis; it draws only if ``wanted()`` when its answer is there."""

    def end():
        unwatch(key)
        out_of_date(title)

    def changed():
        clear()
        if again is None or not _small(document_name, names):
            end()
            return
        watch(key, document_name, changed, names, None, place)  # the next change starts the wait again
        run = _RUNS[key] = object()
        _later(QUIET_MS, lambda: start(run))

    def start(run):
        if _RUNS.get(key) is not run:
            return
        document = _document(document_name)
        if document is not _app().ActiveDocument:  # an analysis reads the active document
            end()
            return
        if any(face_hide.mesh_stale(getattr(document.getObject(name), "ViewObject", None)) for name in names):
            _later(100, lambda: start(run))
            return
        again(lambda: _RUNS.get(key) is run)

    watch(key, document_name, changed, names, since, place)


def out_of_date_text() -> str:
    return tr("Out of date: the model has changed. Run the analysis again.")


def out_of_date(title) -> None:
    try:
        from .statusbar import user_message  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from statusbar import user_message  # type: ignore[no-redef]  # noqa: PLC0415
    user_message("[FoamCAD] %s: %s\n" % (tr(title), out_of_date_text()))


def _small(document_name, names) -> bool:
    bodies = state(document_name, names, False)
    return all(body is not None and body[1] is None for body in bodies) and sum(
        shape.countElement("Face") for shape, _mesh, _place in bodies) <= FACE_LIMIT


def _later(ms, function) -> None:  # pragma: no cover - needs Qt
    from PySide import QtCore  # noqa: PLC0415

    QtCore.QTimer.singleShot(ms, function)


def _changed(document_name) -> None:
    if not any(entry[0] == document_name for entry in _WATCHES.values()):
        return
    if not _CHANGED:
        _later(0, _flush)
    _CHANGED.add(document_name)


def _flush() -> None:
    names = set(_CHANGED)
    _CHANGED.clear()
    for key, entry in list(_WATCHES.items()):
        document_name, callback, bodies, place, before = entry
        if document_name not in names or _WATCHES.get(key) is not entry:
            continue
        if bodies is not None:
            now = state(document_name, bodies, place)
            if _same(before, now):
                continue
            entry[4] = now
        try:
            callback()
        except Exception as exc:  # noqa: BLE001 - one display failing must not stop the others
            _app().Console.PrintWarning("[FoamCAD] display %s could not follow the model: %s\n" % (key, exc))


class _Observer:
    def _object(self, obj):
        try:
            _changed(obj.Document.Name)
        except (AttributeError, ReferenceError):  # its document is closing
            pass

    def slotChangedObject(self, obj, prop):  # noqa: N802 - FoamCAD observer slot names
        if prop in _PROPERTIES:
            self._object(obj)

    def slotCreatedObject(self, obj):  # noqa: N802
        self._object(obj)

    def slotDeletedObject(self, obj):  # noqa: N802
        self._object(obj)

    def slotUndoDocument(self, document):  # noqa: N802
        _changed(document.Name)

    def slotRedoDocument(self, document):  # noqa: N802
        _changed(document.Name)

    def slotDeletedDocument(self, document):  # noqa: N802
        for key, entry in list(_WATCHES.items()):
            if entry[0] == document.Name:
                unwatch(key)


__all__ = ["FACE_LIMIT", "follow", "out_of_date", "out_of_date_text", "state", "unwatch", "watch"]
