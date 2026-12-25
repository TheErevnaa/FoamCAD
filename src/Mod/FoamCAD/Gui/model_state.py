# SPDX-License-Identifier: LGPL-2.1-or-later
"""Reuse exact state digests until native document notifications invalidate them."""

from foamcad.scene.model import GRID_OBJECT, LIGHT_OBJECT, SCENE_OBJECT


#: Properties whose change is a model change for `generation` (PLAN-021: the stamp a tool form is checked
#: against). Name and type changes arrive as created/deleted objects.
MODEL_PROPERTIES = frozenset({"Shape", "Placement"})
#: BUG-5028: the display scene is not the model. A new document gets its scene a moment after it opens; a tool
#: opened before that is not stale for it. By name: at slotCreatedObject the type property is not there yet.
SCENE_NAMES = (SCENE_OBJECT, LIGHT_OBJECT, GRID_OBJECT)


def _of_scene(obj):
    return str(getattr(obj, 'Name', '')).startswith(SCENE_NAMES)


class ModelStateCache:
    def __init__(self):
        self.values = {}
        self.generations = {}  # id(document) -> (document, count of model changes seen)
        self.opened = {}  # id(document) -> (document, its count when the open transaction began)
        self.hits = 0
        self.misses = 0

    def generation(self, document):
        entry = self.generations.get(id(document))
        if entry is None or entry[0] is not document:
            entry = self.generations[id(document)] = (document, 0)
        return entry[1]

    def bump(self, document):
        self.generations[id(document)] = (document, self.generation(document) + 1)

    def get(self, document, build):
        key = id(document)
        entry = self.values.get(key)
        if entry is not None and entry[0] is document:
            self.hits += 1
            return entry[1]
        value = build(document)
        self.values[key] = (document, value)
        self.misses += 1
        return value

    def invalidate(self, document, *_args):
        self.values.pop(id(document), None)

    def changed(self, document, *_args):
        self.invalidate(document)
        self.bump(document)

    def slotChangedObject(self, obj, *args):
        self.invalidate(obj.Document)
        if (not args or str(args[0]) in MODEL_PROPERTIES) and not _of_scene(obj):
            self.bump(obj.Document)

    def slotCreatedObject(self, obj, *_args):
        self.invalidate(obj.Document)
        if not _of_scene(obj):
            self.bump(obj.Document)

    slotDeletedObject = slotCreatedObject
    slotRecomputedDocument = invalidate  # a recompute that changed geometry set Shape: counted there
    slotUndoDocument = changed
    slotRedoDocument = changed

    def slotOpenTransaction(self, document, *_args):
        self.opened[id(document)] = (document, self.generation(document))

    def slotCommitTransaction(self, document, *_args):
        self.opened.pop(id(document), None)

    def slotAbortTransaction(self, document, *_args):
        """An aborted transaction (a facade DRY_RUN, a refused command) puts the document back as it was when the
        transaction opened (the signal comes after the rollback): the count goes back too, so an open tool is not
        told the model changed by objects a dry run made and took away (BUG-3173 r2: Check for leaks)."""
        self.invalidate(document)
        entry = self.opened.pop(id(document), None)
        if entry is not None and entry[0] is document:
            self.generations[id(document)] = (document, entry[1])

    def slotDeletedDocument(self, document, *_args):
        self.invalidate(document)
        self.generations.pop(id(document), None)
        self.opened.pop(id(document), None)
    # No slotFinishRestoreDocument: Python observers never receive it (NEW-1).
    # Opening a document creates each object while Restoring, and
    # slotCreatedObject above drops the entry for it.


_CACHE = None


def _cache():
    """The process's notification cache, installed on first use; None when notifications are unavailable."""
    import FoamApp
    global _CACHE
    if _CACHE is None:
        candidate = ModelStateCache()
        try:
            FoamApp.addDocumentObserver(candidate)
        except (AttributeError, RuntimeError):
            return None
        _CACHE = candidate
    return _CACHE


def generation(document):
    """A stamp that changes with every model change of *document*, in constant time; None if unobservable.

    PLAN-021 (2D profile): the exact digest exported every body to BREP (0.45 s on the GUI thread when a
    tool opened on the pavilion). Every Shape or Placement change, created or deleted object, undo and redo
    of the document counts, through the same native notifications the exact digest's cache already trusted.
    Unlike the digest, an undo back to an earlier state is a change too.
    """
    import FoamApp
    native_type = getattr(FoamApp, 'Document', None)
    if not isinstance(native_type, type) or not isinstance(document, native_type):
        return None
    cache = _cache()
    if cache is None:
        return None
    return (str(getattr(document, 'Name', '')), cache.generation(document))


def exact_stamp(document, build):
    """Test doubles and unobservable runtimes keep uncached exact behavior."""
    import FoamApp
    global _CACHE
    native_type = getattr(FoamApp, 'Document', None)
    if not isinstance(native_type, type) or not isinstance(document, native_type):
        return build(document)
    cache = _cache()
    if cache is None:
        return build(document)
    return cache.get(document, build)
