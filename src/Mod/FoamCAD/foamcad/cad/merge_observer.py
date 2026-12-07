# SPDX-License-Identifier: LGPL-2.1-or-later
"""Carry merged tool Bodies along when a base Body moves outside the facade.

App-side, so a headless script (FoamCADCmd) that sets a merged Body's
Placement gets the same result as the property editor in the GUI. Registered
once by the module's Init.py. The GUI sets `skip` so governed commands and
previews, which sync themselves, are left alone.

The same observer drops a container's cached compound when its Group changes (BUG-2986, `clear_shape_cache`).
"""

_INSTANCE = None
#: BUG-2489: the installed observer is also kept on FoamApp under this name. FoamApp holds the registration for
#: the whole process, so a second import of this module (a check that re-imports foamcad from another tree)
#: finds the observer already installed, rather than a None that drops every carried tool.
_SHARED = "_foamcad_merge_observer"


def _installed():
    """The observer `install` registered in this process, whichever copy of this module installed it."""
    if _INSTANCE is not None:
        return _INSTANCE
    import sys
    # no FoamApp loaded (plain Python): nothing can have installed an observer
    return getattr(sys.modules.get("FoamApp"), _SHARED, None)


#: Part's hidden per-object cache of the shape `Part.getShape` builds for a container (an assembly, an App::Part).
SHAPE_CACHE = '_Part_ShapeCache'


def clear_shape_cache(obj):
    """BUG-2986: drop the cached compound of a container whose Group changed, and of the containers above it.

    The cache is cleared only when the container's own group flag is touched, which a change-set apply (a worker
    commit), an undo and a redo do not do: after a GUI Delete Occurrence the assembly kept its two-occurrence
    compound (2000 mm3 for 1000) until something else touched it."""
    try:
        objects = [obj, *getattr(obj, 'InListRecursive', ())]
    except (ReferenceError, RuntimeError):
        return
    for item in objects:
        try:
            if SHAPE_CACHE in item.PropertiesList:
                setattr(item, SHAPE_CACHE, None)  # None clears every cached entry
        except (ReferenceError, RuntimeError, AttributeError, TypeError):
            pass


#: BUG-3069: properties of a child that change its containers' compound. Part drops a container's cache when the
#: container's own Group or Shape changes; an ordinary edit recomputes and touches it, an undo, a redo and a
#: change-set apply do not.
_FEEDS_COMPOUND = frozenset(('Shape', 'Placement', 'Visibility', 'LinkedObject', 'LinkPlacement', 'ElementList'))


def _restoring(obj):
    try:
        document = obj.Document
        return bool(getattr(document, 'Transacting', False) or getattr(document, 'Restoring', False)
                    or getattr(document, 'ApplyingChangeSet', False))
    except (ReferenceError, RuntimeError, AttributeError):
        return False


class MergeFrameObserver:
    def __init__(self):
        self._syncing = False
        # skip(document) -> True leaves this change alone (set by the GUI).
        self.skip = None
        # {document name: (transaction id, [tool names])}: tools moved inside
        # the open transaction, for the facade op that owns it (`take_moved`).
        self._moved = {}

    def slotChangedObject(self, obj, prop='', *_args):
        if prop == 'Group':
            clear_shape_cache(obj)
            return
        if prop in _FEEDS_COMPOUND and _restoring(obj):
            clear_shape_cache(obj)  # BUG-3069: a restored child leaves the containers above with the old compound
        if prop != 'Placement' or self._syncing or getattr(obj, 'TypeId', '') != 'PartDesign::Body':
            return
        try:
            document = obj.Document
            # Undo/redo restores both sides already; a restore is not a move.
            # Applying a replica change set carries the tools' move with it (P2).
            if getattr(document, 'Transacting', False) or getattr(document, 'Restoring', False)                     or getattr(document, 'ApplyingChangeSet', False):
                return
        except (ReferenceError, RuntimeError, AttributeError):
            return
        if self.skip is not None and self.skip(document):
            return
        from .partdesign import sync_merge_frames
        # An open transaction records the tools' move with the Body's: one undo step.
        self._syncing = True
        try:
            moved = sync_merge_frames(document)
        finally:
            self._syncing = False
        import FoamApp
        active = FoamApp.getActiveTransaction()
        if moved and active:
            tid, names = self._moved.get(document.Name, (None, []))
            names = names if tid == active[1] else []
            names += [tool.Name for tool in moved if tool.Name not in names]
            self._moved[document.Name] = (active[1], names)


def take_moved(document) -> list:
    """Names of the tool Bodies carried along in `document`'s open transaction; clears them.

    A facade op that sets a merged Body's Placement headless finds the tools
    already moved here, so it reports these as modified. Moves made in another
    (or no) transaction are never returned.
    """
    observer = _installed()
    if observer is None:
        return []
    import FoamApp
    active = FoamApp.getActiveTransaction()
    tid, names = observer._moved.pop(document.Name, (None, []))
    return names if active and tid == active[1] else []


def install():  # pragma: no cover - application integration
    global _INSTANCE
    if _INSTANCE is None:
        import FoamApp
        _INSTANCE = getattr(FoamApp, _SHARED, None)
        if _INSTANCE is None:  # one observer per process, never a second one beside it
            _INSTANCE = MergeFrameObserver()
            FoamApp.addDocumentObserver(_INSTANCE)
            setattr(FoamApp, _SHARED, _INSTANCE)
    return _INSTANCE
