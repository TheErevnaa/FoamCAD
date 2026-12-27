# SPDX-License-Identifier: LGPL-2.1-or-later
"""Owner-thread snapshots and polling for contained exact preview jobs."""
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from collections import deque
import hashlib
import itertools
import json
import os
import shutil
import tempfile
import threading
import time
import uuid
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]



class _Nothing:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _stage(name, owner='', detail=''):
    """Latency stage for the stall monitor (N9-19); a no-op where the module is loaded standalone."""
    try:
        from .stall_monitor import stage
    except ImportError:
        return _Nothing()
    return stage(name, owner, detail)


def _record_stage(name, owner, ms, detail='', off_gui=False):
    try:
        from .stall_monitor import record
    except ImportError:
        return
    record(name, owner, ms, detail, off_gui)

_CALLBACK = None
_MANAGER = None
# TD-L1-001: a synchronous preview this slow blocked the GUI thread; later
# previews of that document go to the background child whatever its face count.
# _face_cost predicts the common slow cases (dense B-splines and swept
# profiles), and _background adds meshes, point clouds and loose edges,
# before the first.
SLOW_SYNCHRONOUS_S = 0.5
_SLOW = set()


_PENDING = None
#: BUG-1660: (time.monotonic(), text) of the last pending cue; read-back for the live checks.
LAST_PENDING = [None]
PENDING_TEXT = "Calculating the preview. Esc cancels."


@contextmanager
def asynchronous(callback, pending=None):
    """Route a background preview's result to ``callback``.

    ``pending`` (BUG-1660): called with a text before the job is prepared, so the tool can show and paint
    its pending cue first; preparing a heavy snapshot blocks the GUI thread for as long as it takes.
    """
    global _CALLBACK, _PENDING
    previous, _CALLBACK = _CALLBACK, callback
    previous_pending, _PENDING = _PENDING, pending
    try:
        yield
    finally:
        _CALLBACK = previous
        _PENDING = previous_pending


#: A document with this many objects is treated as heavy for the pending cue before the exact cost is known.
HEAVY_OBJECT_HINT = 200
_WAS_BACKGROUND = set()


def likely_heavy(document):
    """Whether a preview of ``document`` is expected to take a while (cheap: no shape is read)."""
    try:
        return (document.Name in _SLOW or document.Name in _WAS_BACKGROUND
                or len(document.Objects) >= HEAVY_OBJECT_HINT)
    except Exception:  # noqa: BLE001 - the cue is advisory
        return False


def announce_pending(document):
    """BUG-1660: show the pending cue at once when this document's preview is likely to take a while.

    Called before the cost check and the facade reconcile, which on a large document already block the
    GUI thread. Likely heavy: an earlier preview of it ran in the background, it is on the slow list, or it
    has many objects. A light document shows nothing (its preview lands inside the budget).
    """
    if likely_heavy(document):
        _announce_pending()


def _announce_pending():
    LAST_PENDING[0] = (time.monotonic(), PENDING_TEXT)
    if _PENDING is not None:
        try:
            _PENDING(PENDING_TEXT)
        except Exception:  # noqa: BLE001 - a cue that cannot be painted must not stop the preview
            pass


def enabled_for(document, command_id):
    # BUG-2629: plan commands too (the child runs them, Host/preview_entry.py); a rule over every face of a large body
    # held the GUI thread for seconds.
    from foamcad.facade.preview import GEOMETRY_COMMANDS, PLAN_COMMANDS
    if _CALLBACK is None or command_id not in GEOMETRY_COMMANDS | PLAN_COMMANDS:
        return False
    return _background(document)


def _background(document):
    import FoamApp
    prefs = FoamApp.ParamGet('User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance')
    if not prefs.GetBool('BackgroundPreview', True):
        return False
    threshold = max(0, prefs.GetInt('BackgroundFaceThreshold', 120))
    # Tiny edits avoid process startup and snapshot overhead. Explicit zero
    # is useful for diagnostics and the live harness.
    count = 0
    for obj in document.Objects:
        linked = getattr(obj, 'LinkedObject', None)
        if linked is not None and getattr(linked, 'Document', document) is not document:
            return False  # Cross-document snapshot relocation is not yet supported.
        shape = getattr(obj, 'Shape', None) if count < threshold else None
        if shape is not None:
            faces = shape.Faces
            for face in faces:
                count += _face_cost(face)
                if count >= threshold:
                    break
            if not faces:  # a wire body or a compound of loose edges
                count += len(shape.Edges) / EDGES_PER_FACE
        mesh = getattr(obj, 'Mesh', None) if count < threshold else None
        if mesh is not None:
            count += getattr(mesh, 'CountFacets', 0) / FACETS_PER_FACE
        points = getattr(obj, 'Points', None) if count < threshold else None
        if points is not None:
            count += getattr(points, 'CountPoints', 0) / POINTS_PER_FACE
    return count >= threshold or document.Name in _SLOW


#: ISSUE-26: B-spline poles that cost a preview about as much as one plain
#: face. A synchronous preview tessellates every body; a 6-face body whose
#: top is a 160x160-pole surface took 5.9 s, a 300x300 one 31 s.
POLES_PER_FACE = 50

#: ISSUE-26: mesh facets that cost a synchronous preview about as much as one
#: plain face (3-6 ms). A mesh has no Shape but is copied with the document:
#: beside a box, 320k facets took 0.65 s and 2M facets 3.4 s (fix3 Y).
FACETS_PER_FACE = 2500

#: ISSUE-26: loose edges (a wire body, an edge compound: no faces) that cost a
#: preview about as much as one plain face. 20000 lines took 3.2 s beside a
#: box and were predicted as nothing (fix4 cost_calibrate2).
EDGES_PER_FACE = 30

#: ISSUE-26: point-cloud points per plain face; 1M points took 0.48 s.
POINTS_PER_FACE = 10000

#: ISSUE-26: a swept surface's cost grows faster than its profile's pole
#: count: an extruded 1000-pole spline took 0.42 s, 2000 poles 4.0 s and 8000
#: poles 183 s, while a flat face bounded by the same 2000-pole spline took
#: 0.09 s (fix4 cost_calibrate). Above this many poles the linear cost is
#: scaled by poles / SWEPT_POLES_KNEE.
SWEPT_POLES_KNEE = 500


def _face_cost(face):
    """Predicted preview cost of ``face`` in plain-face units, before any preview runs."""
    try:
        surface = getattr(face, 'Surface', None)
    except Exception:  # noqa: BLE001 - FoamCAD raises for a surface type it cannot wrap
        return 1
    poles = getattr(surface, 'NbUPoles', 0) * getattr(surface, 'NbVPoles', 0)
    if not poles:  # a swept surface is as dense as its profile curve
        poles = getattr(getattr(surface, 'BasisCurve', None), 'NbPoles', 0)
        return 1 + poles / POLES_PER_FACE * max(1.0, poles / SWEPT_POLES_KNEE)
    return 1 + poles / POLES_PER_FACE


def note_synchronous(document, seconds):
    """Record how long a GUI-thread preview of ``document`` took (TD-L1-001)."""
    if seconds > SLOW_SYNCHRONOUS_S:
        _SLOW.add(document.Name)


def submit(document, facade, command_id, params):
    global _MANAGER
    if _MANAGER is None:
        _MANAGER = Manager()
    return _MANAGER.submit(document, facade, command_id, params, _CALLBACK)


def prime(document, tool=False):
    """Start a preview child now if ``document`` would preview in the background (D-02).

    A child takes about a second to start, which the first preview otherwise
    waits for. It runs outside the GUI thread and exits when left unused.
    ``tool``: a tool with a preview has just opened, so also do the first
    preview's one-time GUI-thread work now rather than after the first value.
    """
    global _MANAGER
    import FoamApp
    try:
        if tool and document is not None:
            _prime_lane(document)      # BUG-2256: the lane is used whether or not `_background` says so
            _warm_repairs(document)    # BUG-3762: the picked legacy body's repair starts now, not in the commit
    except Exception as exc:  # noqa: BLE001 - a head start only
        log = getattr(getattr(FoamApp, 'Console', None), 'PrintLog', None)
        if log is not None:
            log(f'[FoamCAD] preview lane not primed: {exc}\n')
    if document is not None and _lane_serves(document):
        # 2D.5: previews of this document go to the scheduler's lane; a warm contained child would only idle out
        # (30 s, seen live on the pavilion) and its box pass and process start compete with the lane's copy.
        return True
    try:
        busy = _MANAGER is not None and (_MANAGER.current is not None or _MANAGER.pool.runner.primed())
        if busy and not tool:
            return True  # a child is serving a preview or waiting for one
        if document is None or not _background(document):
            return False
        if _MANAGER is None:
            _MANAGER = Manager()
        if not busy:
            _MANAGER.pool.runner.prime()
        if tool:
            _MANAGER.prepare(document)
    except Exception as exc:  # noqa: BLE001 - the first preview starts its own child
        # Priming is only a head start; it must never stop a tool opening.
        log = getattr(getattr(FoamApp, 'Console', None), 'PrintLog', None)
        if log is not None:
            log(f'[FoamCAD] preview child not primed: {exc}\n')
        return False
    return True


#: BUG-3762: (document, body, shape hash) whose repair `_warm_repairs` checked or started already.
_WARMED = set()


#: BUG-4477: a picked body with at least this many faces is not scanned for location chains when a tool opens (the
#: scan writes the whole BRep: 0.3 s on the 2172-face pavilion, the first options card of a session paid 0.43 s on
#: ERE-3); it is sent to the worker, whose `repair` scans it and passes a clean one (as `warm_on_open` does)
SCAN_ON_OPEN_FACES = 500


def _scan_on_open(shape) -> bool:
    """Whether the location-chain scan of `shape` is cheap enough for the GUI thread (`SCAN_ON_OPEN_FACES`)."""
    try:
        return int(shape.countElement("Face")) < SCAN_ON_OPEN_FACES
    except Exception:  # noqa: BLE001 - a stand-in without the topology API: scan it here
        return True


def _warm_repairs(document):
    """BUG-3762: when a tool opens on a picked legacy body (`tolerance_health.damaged`: 0.1 s on 2172 faces), repair it
    on a worker now (`JobHost.warm_repairs`). Its preview and commit then find the repair in the shared cache, or wait
    for the rest of it, instead of the commit paying 25-35 s cold. Each body state is checked once.
    BUG-4366: a body with only long location chains (`closure_health.unclosed`, 0.3 s on the pavilion, memoised)
    is warmed too: `repair` re-closes it, which the commit otherwise paid cold. BUG-4477: a big body is not scanned
    here (`SCAN_ON_OPEN_FACES`); the worker's scan decides."""
    from .preview import lane_enabled
    if not lane_enabled():
        return
    import FoamGui
    from foamcad.cad.closure_health import unclosed
    from foamcad.cad.tolerance_health import damaged
    names = []
    for picked in FoamGui.Selection.getSelectionEx(document.Name):
        obj = picked.Object
        shape = getattr(obj, 'Shape', None)
        if getattr(obj, 'TypeId', '') != 'Part::Feature' or shape is None or shape.isNull():
            continue
        key = (document.Name, obj.Name, shape.hashCode())
        if key in _WARMED or obj.Name in names:
            continue
        if len(_WARMED) > 256:
            _WARMED.clear()
        _WARMED.add(key)
        if damaged(shape) or not _scan_on_open(shape) or unclosed(shape):
            names.append(obj.Name)
    if not names:
        return
    from . import job_host
    from .commands import session
    facade = session(document)
    if facade._policy.extensions:      # the lane is not used for such a document (`preview.request`)
        return
    job_host.host().warm_repairs(document, facade, names)


def warm_on_open(document, facade):
    """Q-A8 (BUG-3762/2372): when a document is opened (the job host's warmer gives it a scheduler), start the cold
    repair of its legacy Part::Feature bodies on a worker, so a Pull commit soon after the open does not wait for it
    (23-26 s per 2172-face body, once per body and machine; the cache keeps it after). Off the GUI thread: the bodies
    are named without a check here, and the worker's `tolerance_health.repair` passes the clean ones in its own scan.
    A preview-lane task: no undo step, no journal entry, the document is not marked modified; the job bar's Cancel or
    closing the document ends it. It stops after `CACHE_KEEP` repairs so it never pushes a repair out of the cache.
    Never raises: a head start only."""
    try:
        from .preview import lane_enabled
        if not lane_enabled() or facade._policy.extensions:   # the lane is not used (`_warm_repairs`)
            return None
        names = [obj.Name for obj in document.Objects
                 if getattr(obj, 'TypeId', '') == 'Part::Feature'
                 and getattr(obj, 'Shape', None) is not None and not obj.Shape.isNull()]
        if not names:
            return None
        from foamcad.cad.tolerance_health import CACHE_KEEP
        from . import job_host
        receipt = job_host.host().warm_repairs(document, facade, names, limit=CACHE_KEEP)
        # BUG-5098: the first body is in repair from the start, so a tool opened on it does not send it again: the
        # second repair only waited for the first (16 s), holding a worker and four of the threads the edit needs.
        # A later body of the list is still sent on its own, ahead of its turn.
        _WARMED.add((document.Name, names[0], document.getObject(names[0]).Shape.hashCode()))
        return receipt
    except Exception as exc:  # noqa: BLE001 - the tool-open warm-up and the commit still repair
        import FoamApp
        log = getattr(getattr(FoamApp, 'Console', None), 'PrintLog', None)
        if log is not None:
            log(f'[FoamCAD] legacy bodies not repaired at open: {exc}\n')
        return None


def _lane_serves(document):
    """Whether `preview.show` sends this document's previews to the scheduler's lane (its test, less the per-call
    ones: a document with custom extensions loses only this head start)."""
    try:
        from .preview import backend_for
        return backend_for(document, None) is not None
    except Exception:  # noqa: BLE001 - unknown: keep the contained child as a head start
        return False


def _prime_lane(document):
    """BUG-2256: warm the scheduler's preview lane (pool and replica) when a tool with a preview opens."""
    from .preview import lane_enabled
    if not lane_enabled():
        return
    from . import job_host
    from .commands import session
    facade = session(document)
    if facade._policy.extensions:      # the lane is not used for such a document (`preview.request`)
        return
    job_host.host().prime_preview(document, facade)


class _OpenPrimer:
    """Primes a child when a document is opened or switched to.

    Python observers get no restore-finished signal; an opened document is
    activated first, so wait until it has finished restoring.
    """
    def slotActivateDocument(self, document):  # noqa: N802 - FoamCAD API
        from PySide import QtCore
        name = document.Name

        def later():
            import FoamApp
            document = FoamApp.getDocument(name) if name in FoamApp.listDocuments() else None
            if document is not None and document.Restoring:
                QtCore.QTimer.singleShot(250, later)
            else:
                prime(document)
        QtCore.QTimer.singleShot(0, later)


_PRIMER = [None]


def install_primer():  # pragma: no cover - GUI
    import FoamApp
    if _PRIMER[0] is None:
        _PRIMER[0] = _OpenPrimer()
        FoamApp.addDocumentObserver(_PRIMER[0])


def cancel():
    if _MANAGER is not None:
        _MANAGER.cancel()


def busy():
    """Whether a background preview is being computed now (ISSUE-25 drag pacing)."""
    return _MANAGER is not None and _MANAGER.current is not None


def _clear_overlay():
    from .preview import clear
    clear()


def diagnostics():
    return _MANAGER.diagnostics() if _MANAGER else {'events': [], 'jobs': []}


# Tools whose result depends on bodies their parameters do not name.
_WHOLE_DOCUMENT = ('CFD.', 'PREP.', 'CAD.ASSEMBLY.', 'PARAM.')


def scope_names(document, command_id, params):
    """Named objects and the largest length in ``params``; None for the whole document (D-02)."""
    import FoamApp
    if command_id.startswith(_WHOLE_DOCUMENT):
        return None
    names, lengths = set(), [1.0]

    def walk(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key == 'through_all' and item:
                    raise LookupError(key)  # extends to the whole document's box
                walk(item)
        elif isinstance(value, (list, tuple, set)):
            for item in value:
                walk(item)
        elif isinstance(value, str):
            if document.getObject(value.split('.')[0]) is not None:
                names.add(value.split('.')[0])
            else:
                try:
                    lengths.append(abs(FoamApp.Units.Quantity(value).Value))
                except Exception:  # noqa: BLE001 - not a quantity
                    pass
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            lengths.append(abs(value))
        elif hasattr(value, 'Value'):
            lengths.append(abs(float(value.Value)))
    try:
        walk(params)
    except LookupError:
        return None
    return (names, max(lengths)) if names else None


def _world_box(obj):
    shape = getattr(obj, 'Shape', None)
    # BUG-3621: a plain group (Symmetry, Pattern) reports its members' shape but is no GeoFeature; its members
    # bring their own boxes. Asking it for a global placement raised and failed the whole scope.
    if shape is None or shape.isNull() or not hasattr(obj, 'getGlobalPlacement'):
        return None
    box = shape.BoundBox
    local = getattr(obj, 'Placement', None)
    placement = obj.getGlobalPlacement()
    if local is None or placement.isSame(local, 1e-9):
        # A copy: the attribute wrapper pins its TopoShape wrapper (ISSUE-25
        # D-09), and preview_scope enlarges the first box in place.
        import FoamApp
        return FoamApp.BoundBox(box)
    # Shape carries the object's own placement; add its containers'.
    return box.transformed(placement.multiply(local.inverse()).toMatrix())


def preview_scope(document, command_id, params, boxes=None):
    """Object names a background preview must copy, or None for the whole document (D-02).

    The named objects, every body whose box meets theirs grown by the largest
    length in the parameters (Pull joins or cuts a body it touches), everything
    depending on those, and their containers. Their own inputs follow in copyObject.
    ``boxes``: name -> world box memo, valid while the document is unchanged.
    """
    found = scope_names(document, command_id, params)
    if found is None:
        return None
    names, margin = found
    boxes = {} if boxes is None else boxes

    def world_box(obj):
        if obj.Name not in boxes:
            boxes[obj.Name] = _world_box(obj)
        return boxes[obj.Name]
    reach = None
    for name in names:
        box = world_box(document.getObject(name))
        if box is not None:
            reach = box if reach is None else reach.united(box)
    if reach is not None:
        reach.enlarge(margin + 1e-3)
        for obj in document.Objects:
            box = world_box(obj) if obj.Name not in names else None
            if box is not None and box.isValid() and reach.intersect(box):
                names.add(obj.Name)
    scope = set()
    for name in names:
        obj = document.getObject(name)
        scope.add(obj.Name)
        scope.update(user.Name for user in obj.InListRecursive)
    for name in tuple(scope):
        parent = document.getObject(name).getParentGeoFeatureGroup()
        while parent is not None and parent.Name not in scope:
            scope.add(parent.Name)
            parent = parent.getParentGeoFeatureGroup()
    return scope


def _save_scoped(document, scope, path):
    """Copy ``scope`` with its inputs into a hidden document and save that; names in the copy."""
    import FoamApp
    import FoamGui
    from foamcad.facade.preview import _name_elements
    from .history_observer import suspend_all
    from .preview import _restore_private_preview_selection, _selection_snapshot
    active = FoamApp.ActiveDocument
    from .toolmode import selection_quiet
    selected = _selection_snapshot(FoamGui.Selection)
    with selection_quiet():  # BUG-1410: the clear and restore are not a pick
        staged = None
        try:
            with suspend_all():
                staged = FoamApp.newDocument('FoamCADPreviewScope', 'Preview', True, True)
                staged.copyObject([document.getObject(name) for name in sorted(scope)], True)
                _name_elements(document, staged)
                copied = {obj.Name for obj in staged.Objects}
                if not scope <= copied:
                    return None  # renamed on copy: the request would name the wrong objects
                staged.saveCopy(str(path))
                return copied
        finally:
            if staged is not None:
                FoamApp.closeDocument(staged.Name)
            # Closing the temporary document normally leaves ``active`` active;
            # activating it again would update every view and command for nothing.
            if (active is not None and active.Name in FoamApp.listDocuments()
                    and getattr(FoamApp.ActiveDocument, 'Name', None) != active.Name):
                FoamApp.setActiveDocument(active.Name)
            _restore_private_preview_selection(document, FoamGui.Selection, selected)


class ChangeEpoch:
    """Cheap owner-thread invalidation; exact BRep checks stay at boundaries.

    Epochs come from one counter, so a document that reuses a closed one's
    id() never sees that document's epoch; closed documents are dropped, or
    every temporary preview document left an entry behind (BUG-200 soak).
    """
    def __init__(self):
        self.epochs = {}
        self.reasons = {}
        self.counter = itertools.count(1)

    def value(self, document):
        return self.epochs.get(id(document), 0)

    def changed(self, document, *_args):
        key = id(document)
        self.epochs[key] = next(self.counter)
        self.reasons[key] = {'document': getattr(document, 'Name', ''),
                             'event': 'document', 'args': [str(a) for a in _args]}

    def slotDeletedDocument(self, document):
        self.epochs.pop(id(document), None)
        self.reasons.pop(id(document), None)

    def slotChangedObject(self, obj, *_args):
        self.changed(obj.Document)
        self.reasons[id(obj.Document)] = {'event': 'object', 'object': obj.Name,
                                         'properties': [str(a) for a in _args]}

    slotCreatedObject = slotChangedObject
    slotDeletedObject = slotChangedObject
    slotUndoDocument = changed
    slotRedoDocument = changed
    slotCreatedDocument = changed
    slotRecomputedDocument = changed


class Manager:
    def __init__(self):
        import FoamApp
        import FoamGui
        from PySide import QtCore
        from Host.preview_pool import PreviewPool, ContainedPreviewRunner
        self.directory = tempfile.TemporaryDirectory(prefix='foamcad-previews-')
        self.root = Path(self.directory.name)
        module = Path(__file__).resolve().parents[1]
        executable = Path(FoamApp.getHomePath()) / 'bin' / ('FoamCADCmd.exe' if os.name == 'nt' else 'FoamCADCmd')
        if not executable.is_file():
            raise RuntimeError(tr('The bundled CAD worker executable is unavailable'))
        environment = dict(os.environ)
        environment['PYTHONPATH'] = str(module) + os.pathsep + environment.get('PYTHONPATH', '')
        self.pool = PreviewPool(ContainedPreviewRunner(self.root/'workers', executable, module, environment))
        self.current = None
        self.snapshot = None
        self.boxes = (None, {})  # (document, epoch) -> world boxes for preview_scope
        self.pending_sources = []
        self.events = deque(maxlen=256)
        self.heartbeat_delays = deque(maxlen=4096)
        self.completed = deque(maxlen=128)
        self.epoch = ChangeEpoch()
        FoamApp.addDocumentObserver(self.epoch)
        self.timer = QtCore.QTimer(FoamGui.getMainWindow())
        self.timer.setInterval(25)
        self.timer.timeout.connect(self.poll)
        self.timer.start()
        QtCore.QCoreApplication.instance().aboutToQuit.connect(self.close)
        self.last_tick = time.monotonic()

    def submit(self, doc, facade, command_id, params, callback):
        from foamcad.agent.codec import encode
        from foamcad.agent.persistence import snapshot
        from foamcad.revision.persistence import encode as encode_regions
        from foamcad.facade.envelope import CommandResult, LifecycleState
        from .options_host import model_stamp, _selection_stamp
        if facade._policy.extensions:
            raise RuntimeError(tr('Background preview requires core handlers without custom extensions'))
        started = time.monotonic()
        _announce_pending()  # BUG-1660: before the snapshot, which is what blocks the GUI thread
        _WAS_BACKGROUND.add(doc.Name)
        # ISSUE-25 D-02: keep the previous overlay until display() replaces
        # it. Removing it here forced a full-scene repaint (about 74 ms at
        # 2000 bodies) between submit and delivery and made the preview flash.
        self.cancel()
        with _stage('resolve', 'preview_jobs.submit', 'model_stamp'):
            stamp = model_stamp(doc)
        with _stage('serialize', 'preview_jobs.submit', 'workflow snapshot + regions'):
            workflow = snapshot(facade)
            regions = encode_regions(facade._regions)
        # Include current semantic/history state, not just the last saved file.
        with _stage('serialize', 'preview_jobs.submit', 'state key'):
            state = json.dumps({'head': str(facade.head), 'stamp': stamp, 'regions': regions,
                                'epoch': self.epoch.value(doc),
                                'graph': workflow['graph']}, sort_keys=True, default=str)
            state_key = hashlib.sha256((str(id(doc))+state).encode()).hexdigest()
        # D-02: copy only what this edit can touch; whole-document saves took
        # seconds on the GUI thread and made the worker redraw every body.
        # Every object change, recompute, undo or close moves the epoch, so the
        # 2000-body box pass runs once per model change, not once per keystroke.
        with _stage('resolve', 'preview_jobs.preview_scope', command_id):
            scope = preview_scope(doc, command_id, params, self._boxes(doc))
        snapshot_key = state_key + '|' + ','.join(sorted(scope or ()))
        cached = self.snapshot is not None and self.snapshot[0] == snapshot_key
        if not cached:
            path = self.root / ('snapshot-'+uuid.uuid4().hex+'.foamcad')
            with _stage('serialize', 'preview_jobs._save_scoped' if scope else 'Document.saveCopy',
                        'scoped snapshot' if scope else 'whole-document snapshot'):
                copied = _save_scoped(doc, scope, path) if scope else None
            if copied is None:
                path.unlink(missing_ok=True)
                with _stage('serialize', 'Document.saveCopy', 'whole-document snapshot'):
                    doc.saveCopy(str(path))
            if self.snapshot is not None:
                self.snapshot[1].unlink(missing_ok=True)
            self.snapshot = (snapshot_key, path, copied)
        with _stage('serialize', 'preview_jobs.submit', 'request files'):
            source = self.root / ('request-'+uuid.uuid4().hex)
            source.mkdir()
            shutil.copyfile(self.snapshot[1], source/'snapshot.foamcad')
        tag = {'document': doc.Name, 'revision': str(facade.head), 'state': state_key}
        request = {'schema': 1, 'command_id': command_id, 'params': encode(params),
                   'workflow': workflow, 'regions': regions,
                   'policy': asdict(facade._policy), 'tag': tag}
        with _stage('serialize', 'preview_jobs.submit', 'request json'):
            (source/'preview.json').write_text(json.dumps(request, allow_nan=False), encoding='utf-8')
        key = hashlib.sha256(json.dumps({'state': state_key, 'command': command_id,
                                        'params': request['params']}, sort_keys=True).encode()).hexdigest()
        with _stage('queue', 'PreviewPool.submit', 'child process request'):
            ticket = self.pool.submit(key, {'source': str(source)})
        self.pending_sources.append((ticket.future, source))
        self.last_tick = time.monotonic()
        self.timer.start()
        self.current = (ticket, doc, facade, stamp, _selection_stamp(), callback, command_id, tag,
                        self.epoch.value(doc), self.snapshot[2])
        self.events.append({'event': 'snapshot', 'snapshot_reused': cached,
                            'elapsed_ms': (time.monotonic()-started)*1000,
                            'objects': len(self.snapshot[2] or doc.Objects),
                            'bytes': self.snapshot[1].stat().st_size})
        return CommandResult(status=LifecycleState.RUNNING, command_id=command_id,
                             message=tr('Calculating exact preview in background; model unchanged.'))

    def _boxes(self, doc):
        """World boxes for preview_scope, kept until the model changes."""
        key = (id(doc), doc.Name, self.epoch.value(doc))
        if self.boxes[0] != key:
            self.boxes = (key, {})
        return self.boxes[1]

    def prepare(self, doc):
        """The first preview's one-time work on the GUI thread: the facade and the world boxes."""
        from .commands import session
        session(doc)
        boxes = self._boxes(doc)
        for obj in doc.Objects:
            if obj.Name not in boxes:
                boxes[obj.Name] = _world_box(obj)

    def poll(self):
        now = time.monotonic()
        delay = max(0, (now-self.last_tick)*1000-25)
        self.last_tick = now
        try:
            self._deliver(delay)
        finally:
            self._clean()  # D-02: after delivery, removing a workspace can take 100 ms

    def _clean(self):
        from Host.preview_pool import remove_private_directory
        remaining = []
        for future, source in self.pending_sources:
            if future.done():
                try:
                    remove_private_directory(source, self.root)
                except OSError as exc:
                    self.events.append({'event': 'cleanup_retry', 'message': str(exc)})
                    remaining.append((future, source))
                except ValueError as exc:
                    self.events.append({'event': 'cleanup_quarantined', 'message': str(exc),
                                        'path': str(source)})
            else:
                remaining.append((future, source))
        self.pending_sources = remaining
        if self.current is None and not remaining:
            self.timer.stop()  # D-08: restarted by submit

    def _deliver(self, delay):
        import FoamApp
        from .options_host import model_stamp, _selection_stamp
        if self.current is None:
            return
        ticket, doc, facade, stamp, selection, callback, command_id, tag, epoch, scope = self.current
        self.heartbeat_delays.append(delay)
        self.events.append({'event': 'heartbeat', 'delay_ms': delay})
        try:
            with _stage('reconcile', 'preview_jobs._deliver', 'epoch + selection check'):
                valid = (FoamApp.ActiveDocument is doc and str(facade.head) == tag['revision']
                         and self.epoch.value(doc) == epoch and _selection_stamp() == selection)
        except RuntimeError:
            valid = False
        if not valid:
            self.events.append({'event': 'stale_discard', 'generation': ticket.generation,
                                'expected_epoch': epoch, 'actual_epoch': self.epoch.value(doc),
                                'epoch_reason': self.epoch.reasons.get(id(doc)),
                                'expected_revision': tag['revision'], 'actual_revision': str(facade.head),
                                'active_document_matches': FoamApp.ActiveDocument is doc,
                                'selection_matches': _selection_stamp() == selection})
            self.cancel()
            _clear_overlay()  # D-02: the kept overlay is stale
            self._notify_cancelled(callback, command_id, tr("Preview is out of date. Reopen the tool for the "
                                                            "current model and selection."))
            return
        with _stage('transfer', 'PreviewPool.take', 'poll child result'):
            payload = self.pool.take(ticket, cache_success=False)
        if payload is None:
            return
        self.current = None
        _record_stage('compute', 'preview worker', payload.get('compute_ms'), command_id, off_gui=True)
        _record_stage('resolve', 'preview worker open', payload.get('open_ms'), command_id, off_gui=True)
        # Exact semantic validation once at delivery, never every 25 ms.
        with _stage('reconcile', 'preview_jobs._deliver', 'model_stamp at delivery'):
            changed = model_stamp(doc) != stamp
        if changed:
            self.events.append({'event': 'stale_discard', 'generation': ticket.generation})
            _clear_overlay()  # D-02: the kept overlay is stale
            self._notify_cancelled(callback, command_id, tr("The model changed. Reopen the tool to preview its "
                                                            "current geometry."))
            return
        from foamcad.facade.envelope import CommandResult, LifecycleState, OperationArtifact
        if payload.get('status') == 'PLANNED' and payload.get('tag') != tag:
            self.events.append({'event': 'tag_mismatch'})
            _clear_overlay()  # D-02: the kept overlay is stale
            self._notify_cancelled(callback, command_id, tr("Preview identity did not match the request. Request "
                                                            "a new preview."))
            return
        from .preview import display, clear
        try:
            result = CommandResult(status=LifecycleState(payload['status']), command_id=command_id,
                                   message=payload.get('message', ''), warnings=payload.get('warnings', []),
                                   artifacts=[OperationArtifact(**a) for a in payload.get('artifacts', [])])
            display(doc, result, scope)
            if result.status is LifecycleState.PLANNED:
                self.pool.cache.put(ticket.key, payload)
        except Exception as exc:
            clear()
            result = CommandResult(status=LifecycleState.FAILED, command_id=command_id,
                                   message=tr("Background preview could not be displayed: {exc}").format(
                                       exc=kernel_words(exc)))
        completion = {'event': 'completion', 'status': result.status.value,
                            'latency_ms': (time.monotonic()-ticket.submitted)*1000,
                            'compute_ms': payload.get('compute_ms'), 'open_ms': payload.get('open_ms'),
                            'idle_ms': payload.get('idle_ms'), 'worker': payload.get('worker'),
                            'runtime_module': payload.get('runtime_module'),
                            'message': result.message}
        self.events.append(completion)
        self.completed.append(completion)
        if callback is not None:
            callback(result)

    @staticmethod
    def _notify_cancelled(callback, command_id, message):
        from foamcad.facade.envelope import CommandResult, LifecycleState
        if callback is not None:
            callback(CommandResult(status=LifecycleState.CANCELLED,
                                   command_id=command_id, message=message))

    def cancel(self):
        self.pool.cancel()
        self.current = None

    def diagnostics(self):
        delays = sorted(self.heartbeat_delays)
        return {'events': list(self.events), 'jobs': self.pool.telemetry(),
                'worker_events': self.pool.runner.telemetry(),
                'completed': list(self.completed),
                'heartbeat_samples': len(delays),
                'heartbeat_delay_p95_ms': delays[int((len(delays)-1)*.95)] if delays else None,
                'heartbeat_delay_max_ms': max(delays) if delays else None,
                'cache_bytes': self.pool.cache.bytes, 'workspace': str(self.root)}

    def close(self):
        import FoamApp
        self.timer.stop()
        FoamApp.removeDocumentObserver(self.epoch)
        self.pool.close()
        # Join outside Qt's owner thread. Keep the TemporaryDirectory alive
        # until cancellation has reaped the child, then remove private files.
        def finish():
            self.pool.close(wait=True)
            self.directory.cleanup()
        threading.Thread(target=finish, name='FoamCAD-preview-cleanup', daemon=False).start()


def _register_metrics_scope():
    """BUG-1483: PREVIEW_ONLY measurements clone the scoped objects, not the whole document."""
    from foamcad.facade import preview as kernel_preview
    kernel_preview.SCOPE_PROVIDER = preview_scope


_register_metrics_scope()
