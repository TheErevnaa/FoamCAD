# SPDX-License-Identifier: LGPL-2.1-or-later
"""Serialised, attributable native view/document lifecycle calls (BUG-1536, BUG-1662, BUG-1750).

The three fault records share a shape: a native Qt/Coin call that creates or destroys a view
(``newDocument``, ``closeDocument``) or draws one (``view.fitAll()``) blocks forever or faults while
another such call is in flight on the same GUI thread, typically because a nested event loop
(``processEvents``, a modal dialog, a paint) re-entered the GUI before the first call returned.
The stacks never showed one cause, so this module does not claim to remove the native defect. It
removes the ways Python can provoke it and makes every remaining occurrence attributable:

* every call runs inside one guard; a lifecycle call that arrives while another is still in flight
  is counted (``reentrant``) and recorded with the outer operation;
* ``fit_all`` never runs inside a lifecycle call, and never on a document that has been closed or a
  view that is no longer the document's active view (the BUG-1536 access violation was a fitAll on
  the view of a closed document); it is re-queued on the event loop a bounded number of times;
* ``fit_all`` never animates (BUG-3259): an animated fit spins a nested event loop, and a close served
  in it freed the view the fit was still using; a close that arrives during any guarded call waits
  for it on the event loop;
* each call is a ``stall_monitor.stage`` named ``native.<op>``, so a hang record's ``open_stages``
  names the call that never returned, and the last operations are kept in a ring (``recent()``).

Pure logic: the host (document table, active view) and the scheduler are injected, so the unit test
needs no Qt.
"""
from __future__ import annotations

import collections
import contextlib
import math
import threading
import time

MAX_DEFERRALS = 20
#: lane R: how often a fit waiting for a view animation looks again (MAX_DEFERRALS of these cover a 500 ms preset)
ANIMATION_POLL_MS = 50
RING = 128


class LifecycleGuard:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.RLock()
        self.stack: list[str] = []
        self.ring: collections.deque = collections.deque(maxlen=RING)
        self.reentrant = 0
        self.skipped = 0
        self.deferred = 0

    @property
    def busy(self) -> bool:
        return bool(self.stack)

    @contextlib.contextmanager
    def call(self, op: str, doc: str = ""):
        with self._lock:
            outer = self.stack[-1] if self.stack else ""
            if outer:
                self.reentrant += 1
            self.stack.append(op)
        started = self._clock()
        self.ring.append({"op": op, "doc": doc, "phase": "begin", "outer": outer, "t": started})
        try:
            yield
        except BaseException as error:
            self.ring.append({"op": op, "doc": doc, "phase": "error", "error": repr(error)[:200],
                              "t": self._clock()})
            raise
        else:
            self.ring.append({"op": op, "doc": doc, "phase": "end", "ms": round((self._clock() - started) * 1e3, 1),
                              "t": self._clock()})
        finally:
            with self._lock:
                self.stack.pop()

    def recent(self, count: int = 16) -> list[dict]:
        return list(self.ring)[-count:]

    def stats(self) -> dict:
        return {"reentrant": self.reentrant, "skipped": self.skipped, "deferred": self.deferred,
                "in_flight": list(self.stack)}


GUARD = LifecycleGuard()


class _QtHost:
    """The real document table / scheduler. Imported lazily: GUI host only."""

    def has_document(self, name: str) -> bool:
        import FoamApp  # noqa: PLC0415
        return name in FoamApp.listDocuments()

    def active_view(self, name: str):
        import FoamGui  # noqa: PLC0415
        gui_doc = FoamGui.getDocument(name)
        return gui_doc.activeView() if gui_doc is not None else None

    def later(self, fn) -> None:
        from PySide6 import QtCore  # noqa: PLC0415
        QtCore.QTimer.singleShot(0, fn)

    def after(self, ms: int, fn) -> None:
        from PySide6 import QtCore  # noqa: PLC0415
        QtCore.QTimer.singleShot(int(ms), fn)

    def when_drawn(self, fn) -> None:
        """``fn`` once no display mesh is pending (big shapes are meshed on a pool and drawn later, PLAN-019 P4)."""
        try:
            import PartGui  # noqa: PLC0415
            PartGui.whenDisplayIdle(fn)
        except Exception:  # noqa: BLE001 - a build without the display queue draws synchronously
            self.later(fn)

    def document(self, name: str):
        import FoamApp  # noqa: PLC0415
        return FoamApp.getDocument(name)

    def close(self, name: str) -> None:
        import FoamApp  # noqa: PLC0415
        if name in FoamApp.listDocuments():
            FoamApp.closeDocument(name)

    def visible_bounds(self, document):
        return visible_bounds(document)

    def framing(self, view, bounds) -> dict:
        return framing(view, bounds)


def _stage(op: str, doc: str):
    from .stall_monitor import stage  # noqa: PLC0415
    return stage("native." + op, "native_calls", doc)


@contextlib.contextmanager
def _guarded(op: str, doc: str, guard: LifecycleGuard):
    with guard.call(op, doc), _stage(op, doc):
        yield


def new_document(name: str, guard: LifecycleGuard = GUARD):
    import FoamApp  # noqa: PLC0415
    with _guarded("new_document", name, guard):
        return FoamApp.newDocument(name)


#: BUG-3259: documents whose close is asked for and not yet done; a deferred frame of one is dropped.
_CLOSING: set = set()


def close_document(name: str, guard: LifecycleGuard = GUARD, host=None) -> bool:
    """Close ``name`` inside the guard. True when it closed now.

    BUG-3259: a request that arrives while another native call is in flight runs in that call's nested event loop
    (a dispatcher request is a queued event); closing then frees the view under the outer call. It is put on the
    event loop instead and runs once the call has returned; until then the document counts as closing."""
    if guard.busy:
        host = host or _QtHost()
        _CLOSING.add(name)
        guard.deferred += 1
        guard.ring.append({"op": "close_document", "doc": name, "phase": "deferred", "outer": guard.stack[-1],
                           "t": time.monotonic()})
        host.later(lambda: close_document(name, guard, host))
        return False
    _CLOSING.add(name)
    try:
        with _guarded("close_document", name, guard):
            (host or _QtHost()).close(name)
    finally:
        _CLOSING.discard(name)
    return True


def _without_animation(view):
    """BUG-3259: a context in which ``view`` fits with no animation. An animated fit runs a nested event loop
    (View3DInventorViewer::animatedViewAll) that serves queued requests -- an agent's document close among them --
    and then reads the viewer that close freed (access violation in SoRenderManager::getViewportRegion)."""
    @contextlib.contextmanager
    def context():
        animated = None
        try:
            animated = bool(view.isAnimationEnabled())
            if animated:
                view.setAnimationEnabled(False)
        except Exception:  # noqa: BLE001 - a view without the switch has no animation to turn off
            animated = None
        try:
            yield
        finally:
            if animated:
                try:
                    view.setAnimationEnabled(True)
                except Exception:  # noqa: BLE001 - the view went away with the fit
                    pass
    return context()


def _animating(view) -> bool:
    """A camera animation (a view preset, an animated fit) is running in ``view``; False when it cannot tell."""
    try:
        return bool(view.isAnimating())
    except Exception:  # noqa: BLE001 - an older core or a stand-in view without the call
        return False


def fit_all(doc_name: str, host=None, guard: LifecycleGuard = GUARD, _attempt: int = 0) -> bool:
    """Fit the active view of ``doc_name``. True when it ran; False when it was skipped or re-queued."""
    host = host or _QtHost()
    if guard.busy:
        if _attempt >= MAX_DEFERRALS:
            guard.skipped += 1
            return False
        guard.deferred += 1
        host.later(lambda: fit_all(doc_name, host, guard, _attempt + 1))
        return False
    if doc_name in _CLOSING or not host.has_document(doc_name):
        guard.skipped += 1
        guard.ring.append({"op": "fit_all", "doc": doc_name, "phase": "skipped-closed", "t": time.monotonic()})
        return False
    view = host.active_view(doc_name)
    if view is None or not hasattr(view, "fitAll"):
        guard.skipped += 1
        guard.ring.append({"op": "fit_all", "doc": doc_name, "phase": "skipped-no-view", "t": time.monotonic()})
        return False
    if _animating(view) and _attempt < MAX_DEFERRALS:
        # lane R: turning animations off for the fit stops a running one (a view preset the user or a script just
        # asked for) and leaves the camera where it started; fit once it has finished
        guard.deferred += 1
        retry = lambda: fit_all(doc_name, host, guard, _attempt + 1)  # noqa: E731
        after = getattr(host, "after", None)
        after(ANIMATION_POLL_MS, retry) if after is not None else host.later(retry)
        return False
    with _guarded("fit_all", doc_name, guard), _without_animation(view):
        view.fitAll()
    return True


def fit_active(guard: LifecycleGuard = GUARD) -> bool:
    """``fit_all`` on the active document (the call sites formerly wrote ``activeView().fitAll()``)."""
    import FoamApp  # noqa: PLC0415
    document = FoamApp.ActiveDocument
    return fit_all(document.Name, None, guard) if document is not None else False


# -- framing on open and import (PLAN-024 1-J, L7 R-001: BUG-2760, 2816, 2894, 2895, 2896) ---------------------------
#
# How much of the model a camera shows is measured as the audit measured it: a 5 x 5 x 5 grid of points spanning the
# bounding box of the visible shapes, projected into the viewport. Big shapes are meshed on a pool and drawn later
# (PLAN-019 P4), and a fit only sees what is drawn, so every framing waits until no display mesh is pending.

GRID = 5
#: A camera that shows fewer than this share of the grid points gets a fit (L7 R-001: "under about half") ...
FIT_BELOW = 0.5
#: Types whose shape is a construction aid, not model (the audit's box left them out the same way).
AID_TYPES = frozenset({"App::Part", "App::Origin", "App::Line", "App::Plane", "App::Point",
                       "PartDesign::Plane", "PartDesign::Line", "PartDesign::Point", "PartDesign::CoordinateSystem"})


def grid_points(bounds, n: int = GRID) -> list:
    """The n x n x n points spanning ``bounds`` = (xmin, ymin, zmin, xmax, ymax, zmax)."""
    x0, y0, z0, x1, y1, z1 = bounds
    steps = [i / (n - 1) for i in range(n)]
    return [(x0 + (x1 - x0) * i, y0 + (y1 - y0) * j, z0 + (z1 - z0) * k) for i in steps for j in steps for k in steps]


def shown_share(pixels, size) -> float:
    """The share of projected points ``pixels`` [(x, y)] inside a viewport of ``size`` = (w, h)."""
    pixels = list(pixels)
    if not pixels:
        return 0.0
    w, h = size
    return sum(1 for x, y in pixels if 0 <= x <= w and 0 <= y <= h) / len(pixels)


def aimed_at(pixels, size) -> bool:
    """Whether the centre of the viewport lies on the screen rectangle around ``pixels``: the camera looks at the
    model. A saved close-up does (it shows a part of the model in the middle of the view); a camera that misses the
    model does not."""
    pixels = list(pixels)
    if not pixels:
        return False
    cx, cy = size[0] / 2.0, size[1] / 2.0
    xs, ys = [p[0] for p in pixels], [p[1] for p in pixels]
    return min(xs) <= cx <= max(xs) and min(ys) <= cy <= max(ys)


def covered_share(pixels, size) -> float:
    """BUG-3763: the share of the screen rectangle around ``pixels`` (the model's projected box) that lies inside a
    viewport of ``size`` = (w, h); 1.0 when nothing was projected. A flat side (the model seen edge-on) counts as one
    pixel wide."""
    pixels = list(pixels)
    if not pixels:
        return 1.0
    share = 1.0
    for axis, extent in ((0, size[0]), (1, size[1])):
        lo, hi = min(p[axis] for p in pixels), max(p[axis] for p in pixels)
        if hi - lo < 1.0:
            lo, hi = (lo + hi) / 2.0 - 0.5, (lo + hi) / 2.0 + 0.5
        share *= max(0.0, min(hi, extent) - max(lo, 0.0)) / (hi - lo)
    return share


#: BUG-3763: a saved camera aimed at the model is a close-up worth keeping only while it shows at least this share of
#: the model's screen box. The pavilion's saved camera (a 4 m patch of a 106 m shell) covers 0.4-0.9 % of it,
#: depending on the window's shape; the audit's genuine close-up (F1d: 30 mm of a 100 mm box) covers about 9 %.
CLOSE_UP_MIN = 0.02


#: The height of the camera every new 3D view starts with (mm).
START_HEIGHT = 4.1421356
#: BUG-2894: how far a stray wheel can have zoomed that camera before the open's framing ran, and still count as the
#: camera nothing framed: notches of the default zoom step (exp(0.2) per notch).
STRAY_NOTCHES = 3
ZOOM_STEP = 0.2


def is_unframed_camera(position, orientation, height=None) -> bool:
    """The camera every new 3D view starts with (at (0, 0, 1) looking down -Z, 4.14 mm high): nothing framed it.

    A document with no saved camera keeps it after the open, and one saved before anything framed its view carries
    it: both open as if no camera had been saved (BUG-2894: every script-saved file of the audit had it).

    BUG-2894 (lane E2): a wheel notch on the new view before the framing ran (live TRIAGE r1: height 5.059 at
    (0.27, 0.13), the start camera times exp(0.2) zoomed at the cursor) made it a "saved" camera aimed at the end of
    a 5 m cylinder, which was kept showing 8% of it. Up to `STRAY_NOTCHES` notches of zoom at a cursor in the view
    (the height scaled, the camera moved in its own plane by less than two view heights) still count as unframed;
    a camera a person framed has another distance, height or direction."""
    x, y, z = (float(v) for v in position)
    if abs(z - 1.0) > 1e-4:
        return False
    q = list(orientation)  # (x, y, z, w): the identity, either sign
    if not (all(abs(v) <= 1e-4 for v in q[:3]) and abs(abs(q[3]) - 1.0) <= 1e-4):
        return False
    if height is None:
        return abs(x) <= 1e-4 and abs(y) <= 1e-4
    spread = math.exp(ZOOM_STEP * STRAY_NOTCHES) * (1 + 1e-6)
    if not START_HEIGHT / spread <= height <= START_HEIGHT * spread:
        return False
    return abs(x) <= 2 * height and abs(y) <= 2 * height


def needs_fit(unframed: bool, shown: float, aimed: bool, covered: float = 1.0) -> bool:
    """L7 R-001: fit when nothing framed the camera, or when it shows under half of the model and is not aimed at it
    (a genuine saved close-up is kept: F1d). BUG-3763: a camera aimed at the model that covers almost none of it
    (under `CLOSE_UP_MIN` of its screen box) is fitted too."""
    return unframed or (shown < FIT_BELOW and (not aimed or covered < CLOSE_UP_MIN))


def _drawn_box(view):
    """The box of what ``view`` (a view provider) draws, or None. W7-X30b (BUG-2226): a framing runs once every mesh
    is drawn, and the drawn box costs ~1 ms where ``Shape.BoundBox`` of a 2,353-face shell took 30-60 ms on the GUI
    thread (BRepBndLib over every face)."""
    try:
        box = view.getBoundingBox()
    except Exception:  # noqa: BLE001 - a view provider without the call, or no 3D view
        return None
    return box if box is not None and box.isValid() else None


def visible_bounds(document):
    """(xmin, ymin, zmin, xmax, ymax, zmax) of the visible shapes and meshes of ``document``; None when none shows."""
    bounds = None
    for obj in document.Objects:
        view = getattr(obj, "ViewObject", None)
        if view is None or not getattr(view, "Visibility", False) or getattr(obj, "TypeId", "") in AID_TYPES:
            continue
        box = None
        try:
            shape = getattr(obj, "Shape", None)
            if shape is not None and not shape.isNull():
                box = _drawn_box(view) or shape.BoundBox
            elif getattr(obj, "Mesh", None) is not None and obj.Mesh.CountPoints:
                box = obj.Mesh.BoundBox
        except Exception:  # noqa: BLE001 - a shape that cannot give its box does not count
            box = None
        if box is None or not box.isValid():
            continue
        b = (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)
        bounds = b if bounds is None else (tuple(min(bounds[i], b[i]) for i in range(3))
                                           + tuple(max(bounds[i], b[i]) for i in range(3, 6)))
    return bounds


def framing(view, bounds) -> dict | None:
    """What ``view``'s camera shows of ``bounds``: the three inputs of :func:`needs_fit`; None for a view without a
    camera (a drawing page active in the document: BUG-4393)."""
    if not (hasattr(view, "getSize") and hasattr(view, "getCameraNode")):
        return None
    import FoamApp  # noqa: PLC0415
    size = tuple(view.getSize())
    pixels = [tuple(view.getPointOnViewport(FoamApp.Vector(*p))) for p in grid_points(bounds)]
    camera = view.getCameraNode()
    height = camera.height.getValue() if hasattr(camera, "height") else None
    return {"unframed": is_unframed_camera(camera.position.getValue(), camera.orientation.getValue().getValue(),
                                           height),
            "shown": shown_share(pixels, size), "aimed": aimed_at(pixels, size),
            "covered": covered_share(pixels, size)}


def frame_now(doc_name: str, *, always: bool = False, host=None, guard: LifecycleGuard = GUARD,
              document=None) -> bool:
    """Fit ``doc_name``'s view if a shape shows and (unless ``always``) :func:`needs_fit` says so. True if fitted.

    ``document``: the document the frame was asked for; a document of the same name made since is not it."""
    host = host or _QtHost()
    if doc_name in _CLOSING or not host.has_document(doc_name):
        return False
    if document is not None and host.document(doc_name) is not document:
        guard.ring.append({"op": "frame", "doc": doc_name, "phase": "skipped-other-document", "t": time.monotonic()})
        return False
    view = host.active_view(doc_name)
    if view is None or not hasattr(view, "fitAll"):
        return False
    bounds = host.visible_bounds(host.document(doc_name))
    if bounds is None:
        return False
    seen = {} if always else host.framing(view, bounds)
    if seen is None:  # BUG-4393: the active view is a drawing page; its fit is the page's, not the model's
        guard.ring.append({"op": "frame", "doc": doc_name, "phase": "skipped-no-camera", "t": time.monotonic()})
        return False
    fit = always or needs_fit(seen["unframed"], seen["shown"], seen["aimed"], seen.get("covered", 1.0))
    guard.ring.append({"op": "frame", "doc": doc_name, "phase": "fit" if fit else "kept", "t": time.monotonic(),
                       **seen})
    return fit_all(doc_name, host, guard) if fit else False


#: A committed result this many times wider than everything before it is a new scale of the model: it is framed.
GREW = 3.0


def grew(old, new) -> bool:
    """The bounds *new* = (xmin .. zmax) are far larger than *old* (None: there was no model before)."""
    def across(b):
        return math.dist(b[:3], b[3:])
    return old is None or across(new) > GREW * across(old)


def frame_new(document, created, host=None, guard: LifecycleGuard = GUARD) -> None:
    """BUG-5182 / 5202: fit the view after a command whose solids *created* (names) are the first of the model or
    dwarf it (a slab in an empty document, an enclosure around a part) and do not fit in the view."""
    old = new = None
    for obj in document.Objects:
        shape = getattr(obj, "Shape", None)
        if shape is None or getattr(obj, "TypeId", "") in AID_TYPES or shape.isNull():
            continue
        if obj.Name in created and not shape.Solids:
            continue
        box = shape.BoundBox
        if not box.isValid():
            continue
        b = (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)
        have = new if obj.Name in created else old
        have = b if have is None else (tuple(map(min, have[:3], b[:3])) + tuple(map(max, have[3:], b[3:])))
        if obj.Name in created:
            new = have
        else:
            old = have
    if new is None or not grew(old, new):
        return
    host = host or _QtHost()
    name = document.Name

    def fit():
        view = host.active_view(name) if host.has_document(name) else None
        seen = host.framing(view, new) if view is not None else None
        if seen is not None and seen["shown"] < 1.0:
            fit_all(name, host, guard)
    host.when_drawn(fit)


def frame(doc_name: str, *, always: bool = False, host=None, guard: LifecycleGuard = GUARD) -> None:
    """:func:`frame_now` once every display mesh is drawn (a fit sees only what is drawn)."""
    host = host or _QtHost()
    document = host.document(doc_name) if host.has_document(doc_name) else None
    if document is None:
        return
    host.when_drawn(lambda: frame_now(doc_name, always=always, host=host, guard=guard, document=document))
