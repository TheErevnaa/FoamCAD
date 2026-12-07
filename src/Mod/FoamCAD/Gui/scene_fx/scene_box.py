# SPDX-License-Identifier: LGPL-2.1-or-later
"""The cached box of the visible model, per document (PLAN-028: nothing walks the scene on a click or drag).

The one scene box of the Scene display: the sun's compass, the point light's drop line, where Add Spot / Add Point
put a light, the shadow maps' fit, the shadow catcher's ground, the automatic AO radius and the dynamic grid's
lowest point all stand on it. Measuring it is a walk over every visible body, so it is never done when a user
clicks or drags: ``box(doc)`` returns the box cached at the last change of the model (or None before the first one).

After a change (``mark_dirty``, debounced ``SETTLE_MS``) the GUI thread takes a snapshot -- a world-placed handle to
each visible body's shape (``foamcad.cad.scene_shapes.shape_of``), in slices of at most ``SLICE_S`` -- and a worker
thread measures the boxes from it. The result comes back through a queued Qt signal, and ``listeners`` are told on
the GUI thread. The worker reads only the shape handles it was given (never the document). A shape's box is
one OCCT call that holds the GIL, so the GUI thread can still wait for one such call, never for the walk.

While a task panel of another workbench is open (Pad, a sketch's plane choice, an attachment ...) a box that is
already known is not measured again (upstream SceneFX/pauses.py ``feature_panel``, PLAN-028 PA NV07): its
preview comes and goes in the model, and the lights, shadows and gizmos standing on the box would jump with it.
The change is held and measured once the panel closes (checked every ``PANEL_RECHECK_MS``).
"""

from __future__ import annotations

import threading
import time

SETTLE_MS = 250
SLICE_S = 0.008
PANEL_RECHECK_MS = 500

_BOXES: dict = {}       # document name -> (xmin, ymin, zmin, xmax, ymax, zmax) or None (nothing visible)
_GENERATION: dict = {}  # document name -> change counter; a stale worker result is dropped
_LANDED: dict = {}      # document name -> the change counter of the box in _BOXES
_PENDING: set = set()
_LISTENERS: list = []
_STATE = {"timer": None, "bridge": None, "slicer": None, "recheck": False}


def union(boxes):
    """The box around `boxes` (each (xmin, ymin, zmin, xmax, ymax, zmax)); None when there are none."""
    boxes = [b for b in boxes if b is not None]
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), min(b[2] for b in boxes),
            max(b[3] for b in boxes), max(b[4] for b in boxes), max(b[5] for b in boxes))


def _finite(box) -> bool:
    import math

    return box is not None and all(math.isfinite(v) and abs(v) < 1e8 for v in box)


def measure(snapshot):
    """Worker side: the box of every world-placed shape in `snapshot`. Pure but for the shape calls."""
    boxes = []
    for shape in snapshot:
        try:
            bb = shape.BoundBox
            box = (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)
        except Exception:  # noqa: BLE001 - an empty or broken shape adds nothing
            continue
        if _finite(box) and box[0] <= box[3]:
            boxes.append(box)
    return union(boxes)


def box(doc):
    """The cached box of `doc`'s visible model, or None (nothing visible, or not measured yet)."""
    try:
        return _BOXES.get(doc.Name)
    except Exception:  # noqa: BLE001 - a closed document
        return None


def measured(doc) -> bool:
    try:
        return doc.Name in _BOXES
    except Exception:  # noqa: BLE001
        return False


def when_measured(doc, callback) -> None:  # pragma: no cover - GUI
    """`callback(box)` now when `doc`'s box is known, else once the worker hands it back (measured meanwhile)."""
    if measured(doc):
        callback(box(doc))
        return
    name = doc.Name

    def once(landed):
        if landed == name:
            _LISTENERS.remove(once)
            callback(_BOXES.get(name))

    _LISTENERS.append(once)
    if name not in _PENDING:
        mark_dirty(doc)


def ensure(doc) -> None:  # pragma: no cover - GUI
    """Ask for `doc`'s box when it was never asked for (a measure asked earlier lands later on its own)."""
    try:
        if doc.Name in _BOXES or doc.Name in _GENERATION:
            return
    except Exception:  # noqa: BLE001
        return
    mark_dirty(doc)


def busy() -> bool:
    """A box was asked for and has not landed yet (GUI checks wait on this)."""
    return any(_LANDED.get(name) != generation for name, generation in _GENERATION.items())


def forget(name: str) -> None:
    _BOXES.pop(name, None)
    _GENERATION.pop(name, None)
    _LANDED.pop(name, None)
    _PENDING.discard(name)


def held_back(name: str, panel_open: bool) -> bool:
    """Whether the change of `name`'s model waits (NV07): a task panel is open and its box is already known."""
    return bool(panel_open) and name in _BOXES


def _feature_panel() -> bool:  # pragma: no cover - GUI
    """A task panel is open (FoamCAD's own options panels are docks, not task panels)."""
    try:
        import FoamGui

        return bool(FoamGui.Control.activeDialog())
    except Exception:  # noqa: BLE001 - no GUI
        return False


def _recheck():  # pragma: no cover - GUI
    _STATE["recheck"] = False
    _start_snapshots()


def mark_dirty(doc) -> None:  # pragma: no cover - GUI
    """The model of `doc` changed: measure it again once it has settled."""
    try:
        name = doc.Name
    except Exception:  # noqa: BLE001
        return
    _GENERATION[name] = _GENERATION.get(name, 0) + 1
    _PENDING.add(name)
    timer = _timer()
    if timer is not None:
        timer.start()


def _timer():  # pragma: no cover - GUI
    if _STATE["timer"] is None:
        try:
            import FoamGui
            from PySide import QtCore
        except ImportError:
            return None

        class Bridge(QtCore.QObject):
            measured = QtCore.Signal(str, int, object)

        bridge = Bridge(FoamGui.getMainWindow())
        bridge.measured.connect(_landed, QtCore.Qt.QueuedConnection)
        timer = QtCore.QTimer(bridge)
        timer.setSingleShot(True)
        timer.setInterval(SETTLE_MS)
        timer.timeout.connect(_start_snapshots)
        _STATE["timer"], _STATE["bridge"] = timer, bridge
    return _STATE["timer"]


def _start_snapshots():  # pragma: no cover - GUI
    import FoamApp

    documents = FoamApp.listDocuments()
    panel, held = _feature_panel(), False
    for name in list(_PENDING):
        if held_back(name, panel) and name in documents:
            held = True
            continue
        _PENDING.discard(name)
        doc = documents.get(name)
        if doc is None:
            forget(name)
            continue
        _Slicer(doc, _GENERATION.get(name, 0)).step()
    if held and not _STATE["recheck"]:
        from PySide import QtCore

        _STATE["recheck"] = True
        QtCore.QTimer.singleShot(PANEL_RECHECK_MS, _recheck)


class _Slicer:  # pragma: no cover - GUI
    """Snapshot one document's visible bodies a few milliseconds at a time, then hand them to a worker."""

    def __init__(self, doc, generation):
        self.doc, self.name, self.generation = doc, doc.Name, generation
        self.objects = list(doc.Objects)
        self.index, self.snapshot = 0, []

    def step(self):
        from PySide import QtCore

        from foamcad.cad.scene_shapes import shape_of

        if _GENERATION.get(self.name) != self.generation:
            return  # a newer change restarts the walk
        end = time.perf_counter() + SLICE_S
        try:
            while self.index < len(self.objects) and time.perf_counter() < end:
                obj = self.objects[self.index]
                self.index += 1
                try:
                    shape = shape_of(obj)
                    if shape is not None:
                        self.snapshot.append(shape)
                except Exception:  # noqa: BLE001 - a deleted or half-built object adds nothing
                    continue
        except Exception:  # noqa: BLE001 - the document closed meanwhile
            return
        if self.index < len(self.objects):
            QtCore.QTimer.singleShot(0, self.step)
            return
        snapshot, bridge, name, generation = self.snapshot, _STATE["bridge"], self.name, self.generation

        def work():
            result = measure(snapshot)
            try:
                bridge.measured.emit(name, generation, result)  # queued: lands on the GUI thread
            except RuntimeError:  # the application is closing
                pass

        threading.Thread(target=work, name="foamcad-scene-bounds", daemon=True).start()


def _landed(name, generation, result):  # pragma: no cover - GUI
    if _GENERATION.get(name) != generation:
        return
    _BOXES[name] = result
    _LANDED[name] = generation
    for listener in list(_LISTENERS):
        try:
            listener(name)
        except Exception:  # noqa: BLE001 - a listener must not stop the others
            pass
