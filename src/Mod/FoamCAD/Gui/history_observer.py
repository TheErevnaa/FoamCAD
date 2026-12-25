# SPDX-License-Identifier: LGPL-2.1-or-later
"""Record native edits at transaction boundaries, never at pointer frequency."""
import hashlib
import itertools
import time
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from foamcad.observer import ChangeType, DocumentChangeObserver, DocumentSnapshot, ObjectSnapshot, diff
from foamcad.revision.model import ArtifactStatus, refresh_body_inventory
from foamcad.replica.sliced_snapshot import is_replica_copy

try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

_INSTANCE = None

#: BUG-4347 (b), test only: with this environment variable set to "1" at launch, closing a document keeps this
#: window's recovery checkpoints of it (as a crash does) instead of retiring them (BUG-4132). A replay can then close
#: a scratch-profile FoamCAD gracefully (app_quit discard_unsaved, or the window's own close) and show that the next
#: launch on that profile offers the recovery, without killing a process. Never set it for real use.
KEEP_RECOVERY_ENV = "FOAMCAD_TEST_KEEP_RECOVERY_ON_CLOSE"


#: F-1-11: documents closed without the save the user asked for (it failed, or Save As was cancelled).
_KEPT: set = set()


def keep_recovery(document) -> None:
    """The recovery copies of *document* stay on offer when it closes; called by src/Gui/MainWindow.cpp."""
    _KEPT.add(document.Name)


def keeps_recovery_on_close() -> bool:
    """BUG-4347 (b): whether a document close keeps its checkpoints (the test-only `KEEP_RECOVERY_ENV`)."""
    import os  # noqa: PLC0415

    return os.environ.get(KEEP_RECOVERY_ENV) == "1"


def saved_text(filename) -> str:
    """BUG-3750: the status-line confirmation of a finished Save / Save As."""
    import os  # noqa: PLC0415

    name = os.path.basename(str(filename or ""))
    return (tr("[FoamCAD] Saved %s\n") % name) if name else tr("[FoamCAD] Saved\n")


#: BUG-2478: callables ``f(document)`` run after an undo / redo has re-synced the facade's semantics, so a panel
#: that shows facade state (the Parameters dock's regenerate-pending mark) re-reads it without an observer of its own.
_AFTER_HISTORY = []


def after_history(callback):
    """Call ``callback(document)`` after each undo / redo, once the semantics are synced; registered once."""
    if callback not in _AFTER_HISTORY:
        _AFTER_HISTORY.append(callback)


def _run_after_history(document):
    for callback in list(_AFTER_HISTORY):
        try:
            callback(document)
        except Exception as exc:  # one panel must not break undo for the rest
            try:
                import FoamApp
                FoamApp.Console.PrintWarning('[FoamCAD] after-undo refresh failed: %s\n' % exc)
            except Exception:
                pass


#: D-B059-2: callables ``f(document)`` run when a commit rewrites the document's workflow property (every facade
#: commit, the agent route included), so the Parameters dock follows a parameter an agent registered.
_AFTER_WORKFLOW = []


def after_workflow_write(callback):
    """Call ``callback(document)`` after each write of the workflow property; registered once."""
    if callback not in _AFTER_WORKFLOW:
        _AFTER_WORKFLOW.append(callback)


def _a_copy(document, filename) -> bool:
    """BUG-4412: FinishSave of a file other than the document's own. Save and Save As finish under the document's
    FileName (saveAs sets it first); `Document.saveCopy` refuses that name, so a copy always differs."""
    import os  # noqa: PLC0415

    own = getattr(document, 'FileName', None)
    if not filename or own is None:  # no file name to compare: a save, as before
        return False

    def norm(path):
        return os.path.normcase(os.path.abspath(str(path)))
    own = str(own or '')
    return not own or norm(own) != norm(filename)


def _history_kind(document, obj, args, governed=False) -> str:
    """BUG-4280: how the undo history sees a change of *obj*: 'step' (a transaction records it, or an undo/redo
    restores it), 'derived' (rebuilt from what the history holds: a recompute, a governed section's refresh outside
    any transaction such as a worker's DOC.RECOMPUTE or a preview, or a property the core leaves out of the
    modified mark, NoModify: Visibility) or 'outside' (no undo step records it)."""
    try:
        if document.HasPendingTransaction or document.Transacting:
            return 'step'
        if document.Recomputing or governed:
            return 'derived'
        return 'derived' if args and 'NoModify' in obj.getPropertyStatus(str(args[0])) else 'outside'
    except Exception:  # noqa: BLE001 - cannot tell: count it as outside (the mark then stays, as before)
        return 'outside'


def _stage(name, detail=''):
    """PLAN-019 P4 B0: time a stage of the undo/redo path against the stall monitor (a no-op without one)."""
    try:
        from .stall_monitor import stage
    except Exception:  # not in the GUI package (a plain unit test)
        return nullcontext()
    return stage(name, 'history', detail)


#: BUG-074: {document name: {(object, property): (shape, BREP text or digest)}}.
#: Exporting every shape to BREP made each snapshot cost the whole model's
#: geometry (3.4 s for a 301-object quadcopter), and a governed command takes
#: at least one, so every op slowed as the model grew. An entry is reused
#: only while the object's shape `isEqual` the one it was read from -- same
#: TShape, location and orientation, which a rebuild, move or flip changes.
#: The entry holds that shape, so its TShape cannot be freed and its address
#: reused by a new one. Rebuilt per snapshot, so only live objects are kept.
#: BUG-079: a Link's Shape is a new located copy on every read, so `isEqual`
#: never held and every link was exported each time; the same TShape at the
#: same matrix and orientation writes the same BREP.
_BREPS = {}

#: Documents tracked at once; the oldest is dropped first.
_BREPS_DOCUMENTS = 8

#: Documents FoamCAD makes without a view or a history (`isolated_facade`, the background preview's scoped copy).
_HIDDEN_DOCUMENTS = ('FoamCADPreview',)


#: BUG-1655: a shape met for the first time while a document is baselined (its first snapshot, right after it was
#: read) is not exported: 289 `exportBrepToString` calls were 3.0 s of GUI-thread time after opening a real 19 MB
#: model, to produce digests that only matter if the shape is later rebuilt. It gets a token instead, and the shape is
#: kept in the cache. If the shape is later replaced, the old and the new one are exported then and compared, so a
#: rebuild with identical geometry still reads as no change (exactly what the digest gave), and a different one as an edit.
_COLD = itertools.count(1)
_COLD_PREFIX = 'cold:'


def _is_cold(entry):
    return entry is not None and isinstance(entry[1], str) and entry[1].startswith(_COLD_PREFIX)


#: BUG-2224: the cache key suffix holding the entries a key held before its current one, newest first, at most
#: `_PRIORS`. Undo and redo put back the very shape a property held before (the transaction keeps a copy of the
#: property, which shares its TShape), so the pavilion Cut's undo and redo each exported the restored Base
#: (420-680 ms, one GUI turn) only to learn the digest the cache had already known for that shape.
_PRIOR = '#prior'
_PRIORS = 2


def _same(entry, shape):
    """`entry` was read from `shape`: same TShape, location and orientation (a Link's located copy included)."""
    try:
        held = entry[0]
        return held is not None and (held.isEqual(shape) or (
            held.isPartner(shape) and held.Orientation == shape.Orientation and held.Matrix == shape.Matrix))
    except Exception:  # not a shape we can identify; read it
        return False


def _priors(cache, key):
    held = cache.get(key + (_PRIOR,))
    return held[1] if held is not None else ()


def _keep_prior(fresh, key, old, priors):
    """Record `priors` for `key` with `old` (the entry it is leaving) in front, at most `_PRIORS`."""
    kept = tuple(e for e in ((old,) if old is not None and old[0] is not None else ()) + tuple(priors)
                 if e[0] is not None)[:_PRIORS]
    if kept:
        fresh[key + (_PRIOR,)] = (None, kept)


def _other_topology(old, new):
    """W7-X35: whether shapes `old` and `new` differ in type or in face, edge or vertex count (no export); False
    when either cannot say. Counted one kind at a time, faces first, so an edit usually costs one count of each."""
    try:
        if old.ShapeType != new.ShapeType:
            return True
        return any(old.countElement(kind) != new.countElement(kind) for kind in ('Face', 'Edge', 'Vertex'))
    except Exception:  # not a TopoShape (a stand-in, a null shape): the export decides
        return False


def _brep(cache, fresh, key, shape, digest, cold=False, compare=True):
    """`shape`'s BREP text (its sha256 hex digest when `digest`), memoised in `cache`.

    `cold`: nothing is known about this key yet and the caller is taking a baseline; answer with a token
    (see `_COLD`) instead of exporting the shape.
    `compare` False: nothing is diffed against this snapshot (it only becomes the new baseline), so a token's
    shape that was replaced gets a new token instead of the export of both shapes (BUG-3282, see `_take`).
    A shape the key held before (an undo or redo restoring it) answers with the value it had then (BUG-2224).
    """
    hit = cache.get(key)
    priors = _priors(cache, key)
    if hit is not None and _same(hit, shape):
        fresh[key] = hit
        _keep_prior(fresh, key, None, priors)
        return hit[1]
    for i, old in enumerate(priors):
        if _same(old, shape):
            fresh[key] = old
            _keep_prior(fresh, key, hit, priors[:i] + priors[i + 1:])
            return old[1]
    if callable(getattr(shape, 'isEqual', None)):
        _keep_prior(fresh, key, hit, priors)
    if ((cold and hit is None) or (not compare and _is_cold(hit))) and callable(getattr(shape, 'isEqual', None)):
        token = _COLD_PREFIX + str(next(_COLD))
        fresh[key] = (shape, token)
        return token
    if hit is not None and callable(getattr(shape, 'isEqual', None)):
        # W7-X35 (BUG-3044, display_undo): a replaced shape whose topology differs is an edit whatever its BREP
        # says; it gets a new token instead of the export (0.3-0.55 s on the GUI thread per undo or redo of the
        # pavilion Cut). The same topology is still exported and compared, so a rebuild reads as no change.
        if _other_topology(hit[0], shape):
            token = _COLD_PREFIX + str(next(_COLD))
            fresh[key] = (shape, token)
            return token
    text = shape.exportBrepToString()
    value = (hashlib.sha256(text.encode('utf-8')).hexdigest() if text else '') if digest else text
    if _is_cold(hit):
        try:
            if hit[0].exportBrepToString() == text:  # rebuilt, same geometry: still the shape the baseline saw
                value = hit[1]
        except Exception:
            pass
    if callable(getattr(shape, 'isEqual', None)):
        fresh[key] = (shape, value)
    return value


#: BUG-2597: the cache key holding the identity (``obj.ID``, never reused) of the object that owns a name's entries.
_IDENTITY = '#id'


def _forget_reused_name(obj, cache, fresh):
    """Drop `cache`'s entries for `obj.Name` when they belong to another object that had the name (BUG-2597).

    A Cut deletes `Body` and the Paste right after it creates a copy that takes the freed name, both between two
    snapshots: the copy's shape was compared with the deleted body's, and as that was a baseline token both were
    exported to tell them apart (two `exportBrepToString` calls, about 1 s on the GUI thread for the pavilion).
    The copy is a new object; its shape gets a token like any shape met for the first time."""
    ident = getattr(obj, 'ID', None)
    if ident is None:
        return
    key = (obj.Name, _IDENTITY)
    held = cache.get(key)
    if held is not None and held[1] != ident:
        for stale in [k for k in cache if k[0] == obj.Name]:
            del cache[stale]
    fresh[key] = (None, ident)


def prime_shape_digest(document, object_name, shape, token):
    """Record `token` as the digest of `shape` on `object_name`, so the next `snapshot` does not serialise
    and hash it (seconds for a large shell). Used for a worker's result, whose own file digest is already
    known; the token only has to be stable while the object keeps this shape, which the cache's
    `isEqual` test guarantees. A later rebuild of the same geometry reads as an edit once, as any new
    shape would for a tracker that cannot tell geometry from identity."""
    name = getattr(document, 'Name', None) or ''
    held = _BREPS.setdefault(name, {})
    key = (object_name, 'Shape')
    old = held.get(key)
    if old is not None and not _same(old, shape):  # an undo of the command puts the old shape back (BUG-2224)
        _keep_prior(held, key, old, _priors(held, key))
    held[key] = (shape, token)
    obj = document.getObject(object_name) if callable(getattr(document, 'getObject', None)) else None
    if getattr(obj, 'ID', None) is not None:
        held[(object_name, _IDENTITY)] = (None, obj.ID)  # the token is this object's (BUG-2597)


def prime_adopted(facade, child, result):
    """`foamcad.sched.adopt.POST_APPLY` hook: a routed command's created and modified shapes, as installed from the
    worker's change set, get a token per adoption, so the snapshot that ends `job_host._on_owner`'s suspension does
    not serialise and hash them on the GUI thread (BUG-2349: 254-549 ms per adoption on the 2172-face pavilion, an
    export of the new shape plus one of the old when that was a baseline token)."""
    document = getattr(facade, '_document', None)
    for ref in (*getattr(result, 'created', ()), *getattr(result, 'modified', ())):
        if getattr(ref, 'kind', 'object') != 'object':
            continue
        obj = document.getObject(ref.identifier) if document is not None else None
        shape = getattr(obj, 'Shape', None)
        if shape is not None and callable(getattr(shape, 'isEqual', None)) and not shape.isNull():
            prime_shape_digest(document, obj.Name, shape, 'routed:%s:%s' % (child.rev_id, obj.Name))


def _object_snapshot(obj, cache, fresh, cold, compare=True):
    _forget_reused_name(obj, cache, fresh)
    properties = {}
    for name in obj.PropertiesList:
        # ShapeMaterial returns a fresh Python wrapper on every read; its
        # address is not a model edit. Appearance belongs to view state.
        if name in ('Shape', 'Proxy', 'ShapeMaterial') or name.startswith('FoamCAD'):
            continue
        try:
            value = getattr(obj, name)
            if callable(getattr(value, 'exportBrepToString', None)):
                value = _brep(cache, fresh, (obj.Name, name), value, False, cold, compare)
            properties[name] = value
        except Exception:
            properties[name] = '<unavailable>'
    shape = getattr(obj, 'Shape', None)
    shape_hash = ''
    if shape is not None and not shape.isNull():
        shape_hash = _brep(cache, fresh, (obj.Name, 'Shape'), shape, True, cold, compare)
    # Same digest ObjectSnapshot.of takes of the BREP bytes, without the bytes.
    return replace(ObjectSnapshot.of(obj.Name, obj.TypeId, properties=properties), shape_hash=shape_hash)


def _evict_documents():
    while len(_BREPS) >= _BREPS_DOCUMENTS:
        # a document holding tokens needs its cache to compare against; lose one that does not first
        oldest = next((name for name, held in _BREPS.items() if not any(_is_cold(e) for e in held.values())),
                      next(iter(_BREPS)))
        del _BREPS[oldest]


#: How many objects a changed one may drag in (links to it, assemblies holding it) before the full walk is cheaper.
_DEPENDENTS_CAP = 400

#: Idle-time catch-up: a slice reads this many objects at a time, for at most this long, once this many are waiting.
_CATCH_UP_CHUNK = 60
_CATCH_UP_BUDGET = 0.015
_CATCH_UP_MIN = 100

#: BUG-5090: what an undo leaves to rebuild runs inside the window only up to this many faces, all of them of the plain
#: kinds below (the scheduler's limit for an edit and what follows it); a few freeform faces can take half a minute.
_INLINE_FACES = 150
_PLAIN_SURFACES = frozenset({'Part::GeomPlane', 'Part::GeomCylinder', 'Part::GeomCone', 'Part::GeomSphere',
                             'Part::GeomToroid'})


def _quick_rebuild(document, names):
    """Whether rebuilding `names` and everything built from them is short enough for the window's thread."""
    objects = {}
    for obj in (obj for obj in document.Objects if obj.Name in names):
        objects[obj.Name] = obj
        objects.update((other.Name, other) for other in getattr(obj, 'InListRecursive', ()))
    faces = 0
    for obj in objects.values():
        shape = getattr(obj, 'Shape', None)
        if shape is None or not hasattr(shape, 'countSubElements'):
            continue
        faces += shape.countSubElements('Face')
        if faces > _INLINE_FACES:
            return False
        try:
            if any(face.Surface.TypeId not in _PLAIN_SURFACES for face in shape.Faces):
                return False
        except Exception:  # noqa: BLE001 - a surface that cannot be read is no plain one
            return False
    return True


#: BUG-4555: a transaction that changed at least this many objects (a script creating a thousand) is reconciled and
#: its object states recorded in idle slices after the commit, not inside it: reading every new shape (each copy
#: builds its TopoShape cache) held the GUI thread for seconds.
_BULK_COMMIT = 200


def _with_dependents(document, names, deep=None):
    """`names` plus every object that links to or is built from them; None if that is more than `_DEPENDENTS_CAP`."""
    result = set(names)
    stack = list(result if deep is None else deep)
    while stack:
        obj = document.getObject(stack.pop())
        if obj is None:
            continue
        for parent in getattr(obj, 'InList', ()):
            if parent.Name not in result:
                result.add(parent.Name)
                stack.append(parent.Name)
        if len(result) > len(names) + _DEPENDENTS_CAP:
            return None
    return result


def snapshot_incremental(document, base, names, compare=True):
    """`base` with only the objects in `names` read again; None when that is not possible.

    Equal to `snapshot(document)` provided every object that differs from `base` is in `names`
    (the observer's job). Cost is O(len(names)) object reads plus one pass over the shape cache keys.
    """
    doc_name = getattr(document, 'Name', None) or ''
    cache = _BREPS.pop(doc_name, None)
    if cache is None:  # first snapshot, or evicted: a full walk decides cold/warm
        return None
    sub = {key: hit for key, hit in cache.items() if key[0] in names}
    for key in sub:
        del cache[key]
    fresh = {}
    try:
        result = DocumentSnapshot()
        result.objects = dict(base.objects)
        for name in names:
            obj = document.getObject(name)
            if obj is None:
                result.objects.pop(name, None)
                continue
            # a shape met for the first time gets a token, not an export (see `_COLD`): ~25 ms each on a real model
            result.add(_object_snapshot(obj, sub, fresh, True, compare))
    except Exception:
        cache.update(sub)
        _BREPS[doc_name] = cache
        return None
    cache.update(fresh)
    _evict_documents()
    _BREPS[doc_name] = cache
    return result


def snapshot(document, compare=True):
    result = DocumentSnapshot()
    doc_name = getattr(document, 'Name', None) or ''
    cache = _BREPS.pop(doc_name, {})
    fresh = {}
    cold = not cache  # the document's first snapshot with shapes: a baseline, see `_COLD`
    for obj in document.Objects:
        result.add(_object_snapshot(obj, cache, fresh, cold, compare))
    _evict_documents()
    _BREPS[doc_name] = fresh
    return result


class HistoryObserver:
    def __init__(self, session, take_snapshot=snapshot, persist=None, before_save=None,
                 recovery_store=None, defer=None):
        self.session = session
        # defer(msec, callback): QTimer.singleShot in the GUI. Work that must
        # not run inside FoamCAD's undo/redo signal is queued through it.
        self.defer = defer
        self.snapshot = take_snapshot
        # Incremental refresh is only valid for the real snapshot (a test's stand-in has no object signals).
        self.incremental = take_snapshot is snapshot
        self.persist = persist
        self.before_save = before_save
        self.recovery_store = recovery_store
        self.states = {}
        self.global_depth = 0
        # D-02: once object signals are connected (install()), a document with
        # no change signal since its last snapshot needs no new snapshot.
        self.track_changes = False
        # D-09: releases the closed document's Facade (install(): forget).
        self.on_deleted = None
        self.on_opened = None  # BUG-4494: called once a document has finished opening
        # BUG-4280: {document key: undo steps from the last save (or the open) to now; None: no longer reachable}
        # and the GUI's modified mark (install(): `is_modified(name)`, `clear(name)`).
        self.saved_at = {}
        #: BUG-5030: whether a worker is writing the document: its own end says if edits came in meanwhile
        self.save_running = None
        self.modified_mark = None
        self._reclear = set()  # BUG-4280: documents with a queued `_keep_saved_mark` clear

    @staticmethod
    def _key(document):
        # Python wrappers of one App.Document are not identity-stable, so
        # id() leaks entries for closed documents. The document name is.
        try:
            name = getattr(document, 'Name', None)
        except (ReferenceError, RuntimeError):
            name = None
        return name if isinstance(name, str) and name else id(document)

    @staticmethod
    def _alive(document):
        try:
            getattr(document, 'Restoring', False)
            return True
        except Exception:
            return False

    def _live_states(self):
        # Drop states whose document was closed without a delete signal.
        for key, state in list(self.states.items()):
            if self._alive(state['document']):
                yield state
            else:
                self.states.pop(key, None)

    def state(self, document):
        key = self._key(document)
        state = self.states.get(key)
        if state is not None and state['document'] is not document                 and not self._alive(state['document']):
            self.states.pop(key, None)
        if key not in self.states:
            seq = self._change_seq(document)
            self.states[key] = {'document': document, 'baseline': self.snapshot(document), 'seq': seq,
                                'names': set(), 'deep': set(), 'live': None, 'dirty': False, 'depth': 0, 'label': 'Native edit', 'loading': False,
                                'changed': False,
                                'source_path': str(getattr(document, 'FileName', '') or '')}
            self._associate_recovery_source(document, self.states[key]['source_path'])
        return self.states[key]

    @staticmethod
    def _change_seq(document):
        """The document's change-journal position, or None when it has none (a stand-in, an old build)."""
        try:
            return int(document.ChangeSeq)
        except Exception:
            return None

    def _history_names(self, state, document):
        """BUG-2225: the objects an undo/redo changed since the baseline, so the next snapshot reads only those.

        The journal behind `Document.changedSince` records what a transaction restored (objects, properties and
        deletions), which the object signals do not cover. None means "cannot tell": a full walk, as before.
        """
        names = state.get('names')
        seq = state.get('seq')
        if names is None or seq is None or not (self.incremental and self.track_changes):
            return None
        try:
            rows = document.changedSince(seq)
            found = {row[1] for row in rows['changed']} | {row[1] for row in rows['deleted']}
        except Exception:  # the journal cannot serve that far back, or the document has none
            return None
        state['deep'] = state['deep'] | found  # what is built from a restored object is read again too
        return names | found

    def _can_refresh(self, state, document):
        return bool(self.incremental and self.track_changes and state.get('names') is not None
                    and state.get('baseline') is not None and not state.get('loading')
                    and not getattr(document, 'Restoring', False))

    def _advance(self, state, document, names, compare=True):
        """Read `names` (and what depends on them) again into `state['live']`; False if that is not possible."""
        deep = state['deep'].intersection(names)
        wanted = _with_dependents(document, names, deep)
        if wanted is None:
            return False
        snap = snapshot_incremental(document, state.get('live') or state['baseline'], wanted, compare)
        if snap is None:
            return False
        state['live'] = snap
        state['names'].difference_update(wanted)
        state['deep'].difference_update(wanted)
        return True

    def _take(self, state, document, full=False, compare=False):
        """A snapshot of `document` that becomes `state`'s new baseline.

        Only the objects whose change signals arrived since the last baseline, and the objects that
        depend on them (a Link's shape follows its target without a signal of its own), are read again;
        `_catch_up` may already have done so in idle time. The full walk runs when the signals cannot
        be trusted: `state['names']` is None (undo/redo/abort/restore), the document is loading or
        restoring, signals are not connected, no baseline or shape cache exists, or an object has
        too many dependents to follow.

        `compare`: the snapshot is diffed against the baseline (`reconcile`). Every other caller only keeps it as
        the next baseline, so a shape replaced since the last one (a governed command's result, the recompute job
        after a Paste) is not exported to tell whether its geometry changed (BUG-3282: 0.9 s on the GUI thread
        for the pavilion); the next diffed snapshot compares it if it changes again.
        """
        snap = None
        seq = self._change_seq(document)  # read first: a change during the snapshot is read again next time
        if not full and self._can_refresh(state, document):
            try:
                if self._advance(state, document, list(state['names']), compare):
                    snap = state['live']
            except Exception:
                snap = None
        if snap is None:
            snap = self.snapshot(document) if compare or not self.incremental else snapshot(document, compare=False)
        state['names'] = set()
        state['deep'] = set()
        state['live'] = None
        state['seq'] = seq
        return snap

    def _schedule_catch_up(self, key, state, delay=50):
        if self.defer is not None and not state.get('catchup') and isinstance(key, str):
            state['catchup'] = True
            self.defer(delay, lambda: self._catch_up(key))

    def _catch_up(self, key, budget=_CATCH_UP_BUDGET, chunk=_CATCH_UP_CHUNK):
        """Idle-time refresh of the changed objects, so the save-time snapshot has little left to read."""
        state = self.states.get(key)
        if state is None:
            return
        state['catchup'] = False
        document = state['document']
        if not self._alive(document) or not self._can_refresh(state, document):
            return
        if self.interacting():
            return self._schedule_catch_up(key, state, 250)
        end = time.perf_counter() + budget
        try:
            while state['names'] and time.perf_counter() < end:
                if not self._advance(state, document, list(itertools.islice(state['names'], chunk))):
                    return  # the save-time snapshot will do the full walk
        except Exception:
            return
        if state['names']:
            self._schedule_catch_up(key, state, 30)

    def _associate_recovery_source(self, document, source_path=''):
        """Adopt the prior session's checkpoints of this source (BUG-4082: on the store's worker, not here).

        Called from document open and the 100 ms restore timer, i.e. on the GUI thread; the association scans the
        whole recovery store and hashes files, so it runs on the store's worker when the store has one."""
        if self.recovery_store is None or not source_path:
            return 0
        try:
            run = getattr(self.recovery_store, 'associate_source_async', None)
            if run is not None:
                return int(bool(run(document, source_path)))
            return self.recovery_store.associate_source(document, source_path)
        except Exception:
            return 0

    def reconcile(self, document, label='Native edit'):
        if not self._alive(document):
            self.states.pop(self._key(document), None)
            return []
        state = self.state(document)
        if getattr(document, 'Restoring', False):
            state['loading'] = True
            return []
        if state['loading']:
            state['baseline'] = self._take(state, document, full=True)
            state['loading'] = False
            return []
        if state['depth'] or self.global_depth:
            return []
        if self.track_changes and not state.get('dirty', True):
            return []
        after = self._take(state, document, compare=True)
        state['dirty'] = False
        before = state['baseline']
        if not diff(before, after):
            state['baseline'] = after
            return []
        facade = self.session(document)
        observer = DocumentChangeObserver(journal=facade.journal, policy=facade._policy)
        observer.set_baseline(before)
        revision = facade._graph.branch(actor='human')
        changes = observer.observe(after, revision=revision.rev_id,
                                   source='native/checkpoint-only: ' + label)
        revision.validation_status = ArtifactStatus.REQUIRES_REVIEW
        entry = list(facade.journal)[-1]
        revision.record_operation(entry.entry_id)
        # F-1-10: the bodies as the edit left them, or Compare Revisions reports no change
        for change in changes:
            if change.change_type is ChangeType.OBJECT_DELETED:
                revision.body_inventory.pop(change.object_name, None)
        refresh_body_inventory(revision, document, {change.object_name for change in changes if change.is_geometric})
        facade._graph.commit(revision.rev_id)
        carry = getattr(facade, 'carry_membership_to_head', None)
        if carry is not None:
            carry(revision.parent)
        state['baseline'] = after
        return changes

    @contextmanager
    def suspend(self, document):
        state = self.state(document)
        if not state['depth']:
            self.reconcile(document, 'Native edit before governed command')
        state['depth'] += 1
        try:
            yield
        finally:
            state['depth'] -= 1
            if not state['depth']:
                # BUG-1655: the entry reconcile left the baseline current; a section that raised no object signal
                # (a Save that persisted nothing new) changed nothing, so it needs no second whole-document snapshot.
                if not (self.track_changes and not state.get('dirty', True) and not state['loading']):
                    state['baseline'] = self._take(state, document)
                    state['dirty'] = False

    @contextmanager
    def suspend_all(self):
        if not self.global_depth:
            for state in list(self._live_states()):
                self.reconcile(state['document'], 'Native edit before preview')
        self.global_depth += 1
        try:
            yield
        finally:
            self.global_depth -= 1
            if not self.global_depth:
                for state in list(self._live_states()):
                    if self.track_changes and not state.get('dirty', True):
                        continue
                    state['baseline'] = self._take(state, state['document'])
                    state['dirty'] = False

    def slotCreatedDocument(self, document):
        # BUG-1651: a preview clone is a disposable hidden document; it has no history to observe, and tracking
        # it made every one of the ~8,000 property signals of its 400-object copy a state update.
        if str(getattr(document, 'Name', '') or '').startswith(_HIDDEN_DOCUMENTS):
            return
        self.state(document)

    def slotDeletedDocument(self, document):
        # BUG-4132: a close in this live process was answered (save prompt, script, document_close save or
        # discard_unsaved), so this window's own checkpoints of it retire. A crash or a hang restart keeps them.
        kept = document.Name in _KEPT
        _KEPT.discard(document.Name)
        if self.recovery_store is not None:
            try:
                retire = None if kept or keeps_recovery_on_close() else getattr(self.recovery_store, 'retire_closed', None)
                (retire or self.recovery_store.forget)(document)
            except Exception:
                pass
        key = self._key(document)
        self.states.pop(key, None)
        self.states.pop(id(document), None)
        self.saved_at.pop(key, None)
        try:
            from foamcad.facade.history import forget_states
            forget_states(document)
        except Exception:
            pass
        if not str(getattr(document, 'Name', '') or '').startswith(_HIDDEN_DOCUMENTS):
            from foamcad.revision.persistence import forget_closed_pieces
            forget_closed_pieces()  # open-190 A-D2: the closed document's head_state memo pinned pymalloc arenas
            from foamcad.cad.tolerance_health import forget_shapes
            forget_shapes()  # open-190 L-1
        _BREPS.pop(key, None)  # BUG-1655: a reopened document of the same name must not meet the closed one's tokens
        if self.on_deleted is not None and isinstance(key, str):
            try:
                self.on_deleted(key)
            except Exception:
                pass

    def slotOpenTransaction(self, document, label):
        state = self.state(document)
        if state['loading'] and not getattr(document, 'Restoring', False):
            state['baseline'] = self._take(state, document, full=True)
            state['loading'] = False
            self._opened(document)
            state['unrecorded'] = [obj.Name for obj in document.Objects]
        names = state.pop('unrecorded', None)
        if names:  # BUG-5090: the state this first edit starts from, as far as no idle slice has recorded it
            self._record_states(document, names)
        state['label'] = str(label)

    #: Properties whose change cannot alter what a Link or an assembly built on the object reads.
    _LOCAL_PROPERTIES = frozenset({'Visibility', 'Label', 'Label2'})

    def _mark_dirty(self, obj, *_args):
        try:
            document = obj.Document
            restoring = getattr(document, 'Restoring', False)
        except (ReferenceError, RuntimeError, AttributeError):
            return None
        if restoring:
            self.state(document)['loading'] = True
            return None
        key = self._key(document)
        state = self.states.get(key)
        at = self.saved_at.get(key)
        if at is not None:
            kind = _history_kind(document, obj, _args, bool(self.global_depth or (state or {}).get('depth')))
            if kind == 'outside':
                self.saved_at[key] = None  # BUG-4280: no undo goes back to the saved state past this change
            elif kind == 'derived' and at == 0:
                self._keep_saved_mark(key)
        if getattr(document, 'ApplyingChangeSet', False):
            # P2: a replica change set touches many objects at once. No per-object bookkeeping;
            # the document is changed and the next snapshot is one full walk (`names` None).
            if state is not None:
                state['dirty'] = True
                state['changed'] = True
                state['names'] = None
            return state
        if state is not None:
            state['dirty'] = True
            state['changed'] = True
            try:
                if state.get('names') is not None:
                    state['names'].add(obj.Name)
                    if not (_args and str(_args[0]) in self._LOCAL_PROPERTIES):
                        state['deep'].add(obj.Name)  # its dependents must be read again too
                    if len(state['names']) >= _CATCH_UP_MIN:
                        self._schedule_catch_up(self._key(document), state)
            except (ReferenceError, RuntimeError, AttributeError):
                state['names'] = None  # cannot tell which object: next snapshot is a full walk
        return state

    # BUG-343: App.Document has no isModified(). The autosave timer asks here
    # which documents changed since their last checkpoint (or real save).

    def unsaved_changes(self, document):
        state = self.states.get(self._key(document))
        return True if state is None else bool(state.get('changed', True))

    def mark_checkpointed(self, document):
        state = self.states.get(self._key(document))
        if state is not None:
            state['changed'] = False

    def mark_changed(self, document):
        state = self.states.get(self._key(document))
        if state is not None:
            state['changed'] = True

    def interacting(self):
        """True while a governed command or a preview owns any document."""
        return bool(self.global_depth or any(s['depth'] for s in self._live_states()))

    def busy(self, document):
        """True while a governed command or a preview owns `document`.

        foamcad.cad.merge_observer carries merged tool Bodies along when a
        base Body moves outside the facade (property editor, Transform); it
        asks this so governed commands, which sync themselves, are left alone.
        """
        state = self.states.get(self._key(document))
        return state is None or bool(state['depth'] or self.global_depth)

    #: Document properties a user edits (BUG-364). The ones a save or load writes
    #: itself (FileName, LastModifiedDate, Uid, TransientDir, ...) are not edits.
    _DOCUMENT_EDIT_PROPERTIES = frozenset({
        'Label', 'Comment', 'Company', 'CreatedBy', 'License', 'LicenseURL', 'Material',
        'Meta', 'ShowHidden', 'UnitSystem', 'OptimizeRecompute', 'PrefAuthor', 'Revision',
    })

    def slotChangedDocument(self, document, prop=''):
        """A document-level property edit has no object change, so only `changed` is set.

        No snapshot is due (`dirty` stays False: no object differs), but the
        document is unsaved and the next autosave checkpoint must include it.
        """
        if str(prop) == 'FoamCADWorkflow' and _AFTER_WORKFLOW and not getattr(document, 'Restoring', False):
            for callback in list(_AFTER_WORKFLOW):  # D-B059-2
                try:
                    callback(document)
                except Exception:  # noqa: BLE001 - a panel must not break the commit
                    pass
        if str(prop) not in self._DOCUMENT_EDIT_PROPERTIES:
            return None
        try:
            if getattr(document, 'Restoring', False):
                return None
        except (ReferenceError, RuntimeError):
            return None
        state = self.states.get(self._key(document))
        if state is not None:
            state['changed'] = True
        if self.saved_at.get(self._key(document)) is not None:
            self.saved_at[self._key(document)] = None  # BUG-4280: document properties have no undo step
        return state

    slotChangedObject = _mark_dirty
    slotCreatedObject = _mark_dirty
    slotDeletedObject = _mark_dirty

    def finish_restores(self):
        for state in list(self._live_states()):
            document = state['document']
            try:
                if state['loading'] and not getattr(document, 'Restoring', False):
                    state['baseline'] = self._take(state, document, full=True)
                    state['loading'] = False
                    self._opened(document)
                    if self.on_opened is not None:
                        self.on_opened(document)
                    if self.defer is not None:
                        key = self._key(document)
                        state['unrecorded'] = [obj.Name for obj in document.Objects]
                        self.defer(0, lambda key=key: self._opened_step(key))
            except (ReferenceError, RuntimeError):
                continue
            if not state['source_path']:
                source_path = str(getattr(document, 'FileName', '') or '')
                if source_path:
                    state['source_path'] = source_path
                    self._associate_recovery_source(document, source_path)

    def restores_pending(self):
        """BUG-2525: whether ``finish_restores`` has work: a document still loading, or a saved file not yet tied
        to its recovery source. With none, its timer may sleep until the next activity."""
        for state in list(self._live_states()):
            try:
                if state['loading'] or (not state['source_path'] and getattr(state['document'], 'FileName', '')):
                    return True
            except (ReferenceError, RuntimeError):
                continue
        return False

    def slotCommitTransaction(self, document):
        self._saved_step(document, 'commit')
        state = self.state(document)
        if self._defer_bulk_commit(document, state):
            return
        self.reconcile(document, state['label'])
        self._record_states(document)

    def _defer_bulk_commit(self, document, state):
        """BUG-4555: True when this commit's snapshot and state record were queued for idle slices (`_bulk_step`).

        Only when the changed objects are known (`names`) and an incremental refresh is possible; otherwise the
        commit reconciles at once, as before. Undo is unaffected: the core's undo history is complete at the
        commit; the native-edit revision only comes a little later, and a state recorded later is still a consistent
        one (`record_consistent_state` skips touched objects), so at worst an undo recomputes."""
        key = self._key(document)
        bulk = state.get('bulk')
        names = state.get('names')
        if bulk is not None:  # a commit while one is pending: its objects join it
            bulk['reconcile'] = True
            bulk['label'] = state['label']
            bulk['record'].extend(names or ())
            return True
        if (self.defer is None or not isinstance(key, str) or names is None or len(names) < _BULK_COMMIT
                or not self._can_refresh(state, document)):
            return False
        state['bulk'] = {'label': state['label'], 'reconcile': True, 'record': list(names)}
        self.defer(0, lambda: self._bulk_step(key))
        return True

    def _bulk_step(self, key, budget=_CATCH_UP_BUDGET, chunk=_CATCH_UP_CHUNK):
        """One idle slice of a deferred bulk commit: read the changed objects, reconcile, then record their states."""
        state = self.states.get(key)
        bulk = state.get('bulk') if state is not None else None
        if bulk is None:
            return
        document = state['document']
        if not self._alive(document):
            state.pop('bulk', None)
            return
        if self.interacting():
            self.defer(250, lambda: self._bulk_step(key))
            return
        end = time.perf_counter() + budget
        if bulk['reconcile']:
            try:
                while (state.get('names') and self._can_refresh(state, document) and time.perf_counter() < end
                       and self._advance(state, document, list(itertools.islice(state['names'], chunk)))):
                    pass
            except Exception:
                pass
            if state.get('names') and self._can_refresh(state, document) and time.perf_counter() >= end:
                self.defer(30, lambda: self._bulk_step(key))
                return
            bulk['reconcile'] = False
            self.reconcile(document, bulk['label'])  # little or nothing left to read (a full walk if a slice failed)
            if time.perf_counter() >= end:
                self.defer(30, lambda: self._bulk_step(key))
                return
        while bulk['record'] and time.perf_counter() < end:
            part, bulk['record'][:] = bulk['record'][:chunk], bulk['record'][chunk:]
            self._record_states(document, part)
        if bulk['record'] or bulk['reconcile']:
            self.defer(30, lambda: self._bulk_step(key))
            return
        state.pop('bulk', None)

    def _opened_step(self, key, budget=_CATCH_UP_BUDGET, chunk=_CATCH_UP_CHUNK):
        """BUG-5090: one idle slice of recording the states of a document just opened, so that the undo of its first
        edit finds them; without them it computed everything the edit had changed again."""
        state = self.states.get(key)
        names = state.get('unrecorded') if state is not None else None
        if not names or not self._alive(state['document']):
            return
        if self.interacting():
            self.defer(250, lambda: self._opened_step(key))
            return
        end = time.perf_counter() + budget
        while names and time.perf_counter() < end:
            part, names[:] = names[:chunk], names[chunk:]
            self._record_states(state['document'], part)
        if names:
            self.defer(30, lambda: self._opened_step(key))

    # BUG-4280: an undo or redo back to the saved state clears the document's modified mark ("*"), as a commercial
    # CAD does. The core keeps the mark once set; FoamCAD counts the undo steps between the last save (or the open)
    # and now: a commit adds one (or, with the saved state in the redo list, which a commit drops, loses it), undo
    # takes one off, redo adds one; a change outside the undo history loses it (`_history_kind`).

    def _opened(self, document):
        """A document just read from its file, with no undo step yet and no mark, is at its saved state."""
        if self.modified_mark is None:
            return
        try:
            fresh = bool(getattr(document, 'FileName', '')) and not document.UndoCount and not document.RedoCount
            fresh = fresh and not self.modified_mark.is_modified(str(document.Name))
        except Exception:  # noqa: BLE001 - a stand-in or a closed document: not tracked
            return
        if fresh:
            self.saved_at[self._key(document)] = 0

    def _saved_step(self, document, step):
        key = self._key(document)
        at = self.saved_at.get(key)
        if at is None:
            return
        if step == 'commit':
            self.saved_at[key] = at + 1 if at >= 0 else None
        else:
            self.saved_at[key] = at - 1 if step == 'undo' else at + 1
            if self.saved_at[key] == 0 and isinstance(key, str):
                # after the history recompute (queued first), whose shape changes set the mark again
                if self.defer is None:
                    self._clear_saved_mark(key)
                else:
                    self.defer(0, lambda: self._clear_saved_mark(key))

    def _keep_saved_mark(self, key):
        """BUG-4280 (R12-C2b): at the saved state, a derived change (the paste's DOC.RECOMPUTE applied from a worker,
        the history recompute, a preview, an aborted transaction) sets the core's mark again, also after an undo
        cleared it; clear it again once that change is done (one queued clear per document)."""
        if self.defer is None or not isinstance(key, str) or key in self._reclear:
            return
        self._reclear.add(key)

        def run():
            self._reclear.discard(key)
            self._clear_saved_mark(key)

        self.defer(0, run)

    def _clear_saved_mark(self, key):
        if self.saved_at.get(key) == 0 and self.modified_mark is not None:
            try:
                self.modified_mark.clear(key)
            except Exception:  # noqa: BLE001 - the mark is furniture; the undo is done
                pass

    def _record_states(self, document, names=None):
        # BUG-2186: what is up to date at a commit boundary is what undo/redo may later restore without a recompute.
        # BUG-4555: `names`, the objects of one slice of a deferred bulk commit
        if str(getattr(document, 'Name', '') or '').startswith(_HIDDEN_DOCUMENTS):
            return
        try:
            from foamcad.facade.history import record_consistent_state
            with _stage('history.record'):
                record_consistent_state(document) if names is None else record_consistent_state(document, names)
        except Exception:  # bookkeeping must never fail a commit
            pass

    def slotAbortTransaction(self, document):
        state = self.state(document)
        state['baseline'] = self._take(state, document, full=True)
        if self.saved_at.get(self._key(document)) == 0:
            self._keep_saved_mark(self._key(document))  # BUG-4280: an aborted step leaves the document as saved

    def slotUndoDocument(self, document):
        state = self.state(document)
        # BUG-4555: a bulk commit still pending is the step just undone; this reconcile covers its unread objects
        state.pop('bulk', None)
        # undo/redo restore objects wholesale, without per-object signals: read what the journal says changed
        # (BUG-2225), or the whole document when it cannot say
        state['names'] = self._history_names(state, document)
        with _stage('history.reconcile', 'Undo'):
            self.reconcile(document, 'Undo')
        with _stage('history.sync_semantics', 'Undo'):
            self._sync_semantics(document)
        _run_after_history(document)
        self._schedule_recompute(document)
        self._saved_step(document, 'undo')

    def slotRedoDocument(self, document):
        state = self.state(document)
        state.pop('bulk', None)
        state['names'] = self._history_names(state, document)
        with _stage('history.reconcile', 'Redo'):
            self.reconcile(document, 'Redo')
        with _stage('history.sync_semantics', 'Redo'):
            self._sync_semantics(document)
        _run_after_history(document)
        self._schedule_recompute(document)
        self._saved_step(document, 'redo')

    def _schedule_recompute(self, document):
        # Redo restores parameters but leaves features touched (TI-B-019).
        # Recompute after the signal returns, never inside it, and look the
        # document up again by name: it may be closed by then.
        if self.defer is None:
            return
        key = self._key(document)
        if isinstance(key, str):
            self.defer(0, lambda: self._recompute_after_history(key))

    def _recompute_after_history(self, key):
        state = self.states.get(key)
        if state is None:
            return
        document = state['document']
        if not self._alive(document):
            self.states.pop(key, None)
            return
        try:
            if not any('Touched' in obj.State for obj in document.Objects):
                return
            # BUG-2186: an object that came back exactly as it was last computed is marked up to date; only the
            # rest recomputes.
            try:
                from foamcad.facade.history import purge_consistent_touched
                with _stage('history.purge'):
                    left = purge_consistent_touched(document)['left']
                if left:  # BUG-2186: say why, so a slow redo names the rule that held its objects back
                    from foamcad.facade.history import explain_left
                    import FoamApp
                    FoamApp.Console.PrintLog('[FoamCAD] history recompute: %d object(s) left Touched: %s\n' % (
                        len(left), '; '.join('%s (%s)' % kv for kv in list(explain_left(document, left).items())[:12])))
            except (ReferenceError, RuntimeError):
                raise
            except Exception:
                left = True
            if not left:
                self._record_states(document)
                self._follow_names(document)
                return
            if left is not True and self._rebuild_on_worker(key, state, left):
                return
            with _stage('history.recompute'):
                document.recompute()
        except (ReferenceError, RuntimeError):
            return
        # The recompute completes the undo/redo step; it is not a new edit.
        if not state['depth'] and not self.global_depth:
            state['baseline'] = self._take(state, document, full=True)
        self._record_states(document)
        if not state['depth'] and not self.global_depth:
            self._heal_after_history(document)

    def _rebuild_on_worker(self, key, state, left):
        """BUG-5090: a rebuild after Undo/Redo that may take long runs as DOC.RECOMPUTE, on a worker and with the job
        bar, as the edit itself did: no undo step, and Redo stays. False: rebuild it here, as before."""
        document = state['document']
        try:
            from .native_tasks import enabled, recompute_scheduled
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from native_tasks import enabled, recompute_scheduled
        if (not enabled() or state['depth'] or self.global_depth or getattr(document, 'RecomputesFrozen', False)
                or _quick_rebuild(document, left)):
            return False

        def done(result):
            if self.states.get(key) is not state or not self._alive(document):
                return  # closed meanwhile
            if result is not None and not (getattr(result, 'succeeded', True) or getattr(result, 'needs_review', False)):
                import FoamApp
                FoamApp.Console.PrintWarning('[FoamCAD] Undo/Redo of %s did not finish cleanly\n' % document.Label)
            self._record_states(document)

        recompute_scheduled(document, then=done)
        return True

    @staticmethod
    def _heal_after_history(document):
        # BUG-3613: undoing a sketch edit renames the edges under a fillet or chamfer that DOC.RECOMPUTE re-attached
        # (outside the undo stack), and this native recompute left it "Invalid edge link"; DOC.RECOMPUTE heals it.
        from foamcad.cad.feature_repair import lost_references
        if not lost_references(document):
            return
        try:
            from .native_tasks import heal_lost_dressups
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from native_tasks import heal_lost_dressups
        try:
            heal_lost_dressups(document, label='Undo/Redo')
        except Exception as exc:  # the undo itself is done; a failed re-attach is reported by the recompute
            import FoamApp
            FoamApp.Console.PrintWarning('[FoamCAD] re-attaching fillets after undo failed: %s\n' % exc)

    def _follow_names(self, document):
        """F-11-27: a rebuild outside a command: the names go to the faces that are theirs now."""
        follow = getattr(self.session(document), 'follow_names', None)
        if follow is not None:
            follow()

    def slotRecomputedDocument(self, document):
        state = self.states.get(self._key(document))
        if (state is None or state['loading'] or state['depth'] or self.global_depth
                or getattr(document, 'Restoring', False) or getattr(document, 'HasPendingTransaction', False)
                or str(getattr(document, 'Name', '') or '').startswith(_HIDDEN_DOCUMENTS)):
            return  # the commit, or the command, does it
        from .commands import _SESSIONS
        from foamcad.revision.persistence import has_metadata
        if document.Name in _SESSIONS or has_metadata(document):  # else nothing is named yet: no session for this
            self._follow_names(document)

    def _sync_semantics(self, document):
        # Region names are outside FoamCAD's transactions; realign them with
        # the geometry the undo stack just restored.
        try:
            sync = getattr(self.session(document), 'sync_semantics_from_document', None)
            if sync is not None:
                sync()
        except Exception as exc:
            try:
                import FoamApp
                FoamApp.Console.PrintWarning(
                    '[FoamCAD] could not restore region names after undo: %s\n' % exc)
            except Exception:
                pass

    def slotStartSaveDocument(self, document, *args):
        # BUG-2661/2663: a worker's replica copy is not a save (no persist, no preview clearing)
        if args and is_replica_copy(args[0]):
            return
        # Restore the real objects before native GUI visibility is serialized.
        # The transient preview is never part of a saved model.
        if self.before_save is not None:
            self.before_save()
        self.reconcile(document, 'Native changes before Save')
        if self.persist is not None:
            with self.suspend(document):
                self.persist(self.session(document))

    def slotFinishSaveDocument(self, document, filename=''):
        # BUG-2663: a replica copy keeps crash recovery, the unsaved flag and the source path
        if is_replica_copy(filename):
            return
        if self._checkpoint_copy(document, filename):
            # BUG-2667: a recovery checkpoint's own copy. The store supersedes this document's older checkpoints
            # (retire while that copy is in flight), but it is not a save: source_path and the unsaved flag stay.
            self._retire_recovery(document, reason='saved', saved_path=filename)
            return
        if _a_copy(document, filename):
            # BUG-4412: a save copy (the agent session's base checkpoint, an execution checkpoint, a workflow bundle,
            # Save a Copy) is not a save. Counted as one, an unsaved document read as saved: the next change outside
            # the undo history cleared its '*', and its unsaved flag, source path and crash recovery went too.
            return
        # FinishSave is emitted only after saveToFile succeeds. This also
        # covers Save As, whose target differs from a checkpoint's old source.
        self._retire_recovery(document, reason='saved', saved_path=filename)
        self.saved_at[self._key(document)] = 0  # BUG-4280
        if self.save_running is None or not self.save_running(document):
            self._clear_saved_mark(self._key(document))  # BUG-5030: the core clears it for its own Save only
        state = self.states.get(self._key(document))
        if state is not None:
            state['changed'] = False
            state['source_path'] = str(filename or getattr(document, 'FileName', '') or '')
        try:  # BUG-3750: a finished Save says so on the status line
            from .statusbar import user_message  # noqa: PLC0415
            user_message(saved_text(filename or getattr(document, 'FileName', '')))
        except Exception:  # noqa: BLE001 - status furniture never turns a save into a failure
            pass

    def _checkpoint_copy(self, document, filename):
        """BUG-2667: `filename` is the payload of the recovery store's checkpoint copy of `document` in flight."""
        probe = getattr(self.recovery_store, 'copy_in_flight', None)
        try:
            return bool(probe is not None and probe(document, filename))
        except Exception:
            return False

    def _retire_recovery(self, document, *, reason, saved_path=''):
        if self.recovery_store is None:
            return 0
        try:
            return self.recovery_store.retire(
                document, reason=reason, saved_path=str(saved_path or ''))
        except Exception as exc:
            # Recovery bookkeeping must not turn a successful native save or
            # close into a failure. Keeping a stale candidate is safer than
            # deleting or partially rewriting its payload.
            try:
                import FoamApp
                FoamApp.Console.PrintWarning(
                    '[FoamCAD] could not retire recovery checkpoints: %s\n' % exc)
            except Exception:
                pass
            return 0


_HISTORY_STEPS = ('Undo', 'Redo')  # i18n-ok: step codes, shown through tr(step)


class FolderShowGuard:
    """Keep a boolean's consumed operands hidden when a folder is shown (BUG-002).

    FoamCAD's folder show (Space on a folder) re-shows every member, so a Cut
    filed with its Base and Tool came back buried under the solid operands.
    The re-hide is deferred until FoamCAD has finished showing the members.
    Governed commands are left alone: CAD.VISIBILITY.SET hides operands
    itself and may show one on purpose (BUG-045).
    BUG-4586: only an operand this show turned on is hidden again; one the user
    had shown on its own stays shown. Every object shown in the same event-loop
    turn is noted, and one deferred flush per turn re-hides and forgets them.
    A body the stock tree eye or Space shows under a visible object built from
    it is named on the status line, as CAD.VISIBILITY.SET does.
    """

    def __init__(self, busy, defer):
        self.busy = busy
        self.defer = defer
        self.folders = []        # (document, folder) shown in this turn
        self.turned_on = {}   # (document, object) name -> object shown in this turn
        self.queued = False

    def slotChangedObject(self, obj, prop='', *_args):
        from foamcad.cad.assembly_operations import _is_container
        if prop != 'Visibility':
            return
        try:
            document = obj.Document
            if not obj.Visibility or getattr(document, 'Restoring', False)                     or getattr(document, 'Transacting', False) or getattr(document, 'ApplyingChangeSet', False) or self.busy(document):
                return
            names = document.Name, obj.Name
            container = _is_container(obj)
        except (ReferenceError, RuntimeError, AttributeError):
            return
        if container:
            self.folders.append(names)
        else:
            self.turned_on[names] = obj
        if not self.queued:
            self.queued = True
            self.defer(0, self._flush)

    def _flush(self):
        folders, turned_on = self.folders, self.turned_on
        self.folders, self.turned_on, self.queued = [], {}, False
        for document_name, folder_name in folders:
            self._rehide(document_name, folder_name, turned_on)
        notes = self._occlusion_notes(turned_on)
        if notes:
            from .statusbar import user_warnings  # noqa: PLC0415
            user_warnings(notes)

    @staticmethod
    def _occlusion_notes(turned_on):
        from foamcad.cad.assembly_operations import occlusion_note
        notes = []
        for names in sorted(turned_on):
            try:
                note = occlusion_note(turned_on[names]) if turned_on[names].Visibility else ""
            except (ReferenceError, RuntimeError, AttributeError):  # deleted since it was shown
                continue
            if note:
                notes.append(note)
        return notes

    @staticmethod
    def _rehide(document_name, folder_name, turned_on=None):
        import FoamApp
        from foamcad.cad.assembly_operations import _consumed_operands, _shown_tree
        document = FoamApp.listDocuments().get(document_name)
        folder = document.getObject(folder_name) if document else None
        if folder is None:
            return
        # BUG-5074: part of the show, not a step of its own: a client that asked for the revision between the two was
        # refused as stale. The show itself, and any edit before this, is still recorded.
        with suspend(document):
            for member in _shown_tree(folder):
                if getattr(member, 'Visibility', False):
                    for operand in _consumed_operands(member):
                        if operand.Visibility and (turned_on is None or (document_name, operand.Name) in turned_on):
                            operand.Visibility = False


class RelationDragGuard:
    """BUG-3625 (R508): a tree drag out of a Symmetry / Pattern group goes through CAD.GROUP.ASSIGN.

    The stock tree moves the object natively (one "Move object" / "Drop object" step), so the group was never told:
    the body that left stayed linked and an emptied group stayed in the tree. Once such a step is committed and
    took members out of a relation group, it is undone and made again as CAD.GROUP.ASSIGN, which detaches what left
    and dissolves a group left with one member (ADR-DM-001 point 3): still one undo step. A drag into a body or a
    part, which no regroup can replay, is left as the tree made it. Governed commands are left alone.

    F-21-3: a drag out of a part or into one goes the same way. The native move took everything linked with the
    dragged object along and converted no Placement, so all of them jumped; CAD.GROUP.ASSIGN moves what was dragged
    and keeps it and the others in their place.
    """

    NATIVE_MOVES = ('Move object', 'Drop object')

    def __init__(self, busy, defer, invoke=None, selected=None):
        self.busy = busy
        self.defer = defer
        self.invoke = invoke
        self.selected = selected or self._selected
        self.before = {}  # {document name: {relation group name: [member names before]}}
        self.parts = {}  # the same of the parts

    @staticmethod
    def _selected(document_name):  # pragma: no cover - application integration
        """The tree selects what was dragged before it commits the step."""
        import FoamGui
        return list(dict.fromkeys(o.Object.Name for o in FoamGui.Selection.getSelectionEx(document_name)))

    def slotBeforeChangeObject(self, obj, prop):
        if prop != 'Group':
            return
        from foamcad.cad.relation_group import relation
        try:
            part = obj.isDerivedFrom('App::Part') if hasattr(obj, 'isDerivedFrom') else False
            if not part and not relation(obj):
                return
            document = obj.Document
            if getattr(document, 'Restoring', False) or getattr(document, 'Transacting', False) \
                    or getattr(document, 'ApplyingChangeSet', False) or self.busy(document):
                return
            members = [member.Name for member in obj.Group]
            (self.parts if part else self.before).setdefault(document.Name, {}).setdefault(obj.Name, members)
        except (ReferenceError, RuntimeError, AttributeError):
            return

    def slotAbortTransaction(self, document):
        self.before.pop(getattr(document, 'Name', None), None)
        self.parts.pop(getattr(document, 'Name', None), None)

    def slotCommitTransaction(self, document):
        before = self.before.pop(getattr(document, 'Name', None), None)
        parts = self.parts.pop(getattr(document, 'Name', None), None)
        if not before and not parts:
            return
        try:
            step = (list(document.UndoNames) or [''])[0]
            name = document.Name
        except (ReferenceError, RuntimeError, AttributeError):
            return
        if step in self.NATIVE_MOVES:
            names = self.selected(name) if parts else []
            self.defer(0, lambda: self.replay(name, before or {}, step, parts or {}, names))

    def replay(self, document_name, before, step, parts=None, names=()):
        import FoamApp
        from foamcad.cad.containers import dragged
        from foamcad.cad.relation_group import moved_out
        from foamcad.facade.history import own_step
        document = FoamApp.listDocuments().get(document_name)
        if document is None or (list(document.UndoNames) or [''])[0] != step or self.busy(document):
            return None  # closed, or something was done since: the native move stays as it is
        across = dragged(document, parts or {}, names)
        plan = across or moved_out(document, before)
        if not plan or None in plan:
            return None
        with own_step():
            document.undo()
        invoke = self.invoke
        if invoke is None:
            try:
                from .commands import invoke
            except ImportError:  # pragma: no cover - FoamCAD's flat module path
                from commands import invoke
        for target, names in plan.items():
            invoke('CAD.GROUP.ASSIGN', group=target, objects=names, **({'across_parts': True} if across else {}))
        return True


def _history_step(entry):
    source = str(getattr(entry, 'source', '') or '')
    for step in _HISTORY_STEPS:
        if source.endswith('checkpoint-only: ' + step):
            return step
    return None


def journal_rows(entries):
    """Rows for the Workflow history: (label, detail, status, children).

    The journal stays append-only and honest; only its presentation folds a
    run of consecutive Undo/Redo observations into one row, so undoing and
    redoing does not bury the real operations (TI-B-020).
    """
    rows = []
    run = []

    def flush():
        if not run:
            return
        counts = [(step, sum(1 for s, _ in run if s == step)) for step in _HISTORY_STEPS]
        label = ', '.join(tr('%s x%d') % (tr(step), n) for step, n in counts if n)
        children = [(_entry_label(e), step, str(getattr(e, 'status', '')), [])
                    for step, e in run]
        rows.append((tr('Undo/Redo (%s)') % label, 'native', 'OBSERVED', children))  # i18n-ok: kind/state codes
        del run[:]

    for entry in entries:
        step = _history_step(entry)
        if step is not None:
            run.append((step, entry))
            continue
        flush()
        rows.append((_entry_label(entry), str(getattr(entry, 'actor', '') or ''),
                     str(getattr(entry, 'status', '')), []))
    flush()
    return rows


def _entry_label(entry):
    # A native checkpoint is named by its transaction ("Edit height"), which
    # reads better than the observer's generic change note.
    source = str(getattr(entry, 'source', '') or '')
    if 'checkpoint-only: ' in source:
        return source.split('checkpoint-only: ', 1)[1]
    note = getattr(entry, 'note', None)
    if note:
        return str(note)
    return str(getattr(entry, 'command_id', '')).replace('.', ' ').title()


class _GuiModifiedMark:  # pragma: no cover - application integration
    """BUG-4280: the "*" of a document's tab and title (`Gui.Document.Modified`)."""

    @staticmethod
    def _document(name):
        import FoamGui
        return FoamGui.getDocument(name)

    def is_modified(self, name):
        return bool(self._document(name).Modified)

    def clear(self, name):
        self._document(name).Modified = False


def install():  # pragma: no cover - application integration
    global _INSTANCE
    if _INSTANCE is not None:
        return _INSTANCE
    import FoamApp
    from .commands import session, forget
    from foamcad.agent.workflow import persist
    from .preview import clear_for_save
    from .autosave import recovery_store
    from PySide import QtCore
    _INSTANCE = HistoryObserver(session, persist=persist, before_save=clear_for_save,
                                recovery_store=recovery_store(),
                                defer=QtCore.QTimer.singleShot)
    for document in FoamApp.listDocuments().values():
        _INSTANCE.state(document)
        _INSTANCE.mark_changed(document)  # edits before install are unknown: checkpoint once
    FoamApp.addDocumentObserver(_INSTANCE)
    _INSTANCE.track_changes = True
    from .autosave import set_tracker
    set_tracker(_INSTANCE)
    _INSTANCE.on_deleted = forget
    from .autosave import warm_workflow
    _INSTANCE.on_opened = warm_workflow
    _INSTANCE.modified_mark = _GuiModifiedMark()
    from .save_driver import driver
    _INSTANCE.save_running = lambda document: document.Name in driver().jobs
    from foamcad.cad.merge_observer import install as merge_observer
    merge_observer().skip = _INSTANCE.busy
    from foamcad.direct import stack
    from .i18n import kernel_words
    from .statusbar import user_error
    stack.tell_user = lambda text: QtCore.QTimer.singleShot(0, lambda: user_error(kernel_words(text)))  # F-24-7
    _INSTANCE.folder_guard = FolderShowGuard(_INSTANCE.busy, QtCore.QTimer.singleShot)
    FoamApp.addDocumentObserver(_INSTANCE.folder_guard)
    _INSTANCE.relation_drag_guard = RelationDragGuard(_INSTANCE.busy, QtCore.QTimer.singleShot)  # BUG-3625
    FoamApp.addDocumentObserver(_INSTANCE.relation_drag_guard)
    _INSTANCE._restore_timer = QtCore.QTimer()
    _INSTANCE._restore_timer.timeout.connect(_INSTANCE.finish_restores)
    _INSTANCE._restore_timer.start(100)
    from .idle_gate import manage  # BUG-2525: asleep while idle with no document loading
    manage(_INSTANCE._restore_timer, quiet=lambda: not _INSTANCE.restores_pending())
    from foamcad.facade.preview import COPY_QUIET
    if _detached_for_copy not in COPY_QUIET:
        COPY_QUIET.append(_detached_for_copy)
    return _INSTANCE


@contextmanager
def _detached_for_copy():  # pragma: no cover - application integration
    """BUG-3504: off while a preview clone is copied. The clone is never tracked (`slotCreatedDocument`), yet each
    of its copy's ~8,000 property signals still reached `_mark_dirty`."""
    import FoamApp
    observer = _INSTANCE
    if observer is None:
        yield
        return
    FoamApp.removeDocumentObserver(observer)
    try:
        yield
    finally:
        FoamApp.addDocumentObserver(observer)


@contextmanager
def suspend(document):
    if _INSTANCE is None:
        yield
    else:
        with _INSTANCE.suspend(document):
            yield


@contextmanager
def suspend_all():
    if _INSTANCE is None:
        yield
    else:
        with _INSTANCE.suspend_all():
            yield
