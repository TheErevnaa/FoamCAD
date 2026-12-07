# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2662: one application-level event filter for every FoamCAD Python filter.

Qt calls each application event filter for every event the application delivers on the GUI thread. With a
dozen Python filters installed one by one, each event crossed into Python a dozen times and each filter
converted ``event.type()`` to an enum again (about 3800 events x 12 filters per card open). This module
installs a single filter on the application. It reads ``event.type()`` once and calls only the filters
registered for that type.

The behaviour matches separately installed filters:
- Filters run newest first, as Qt calls application filters. Installing one again moves it to the front.
- The first filter that returns true consumes the event. The remaining filters and the receiver never see it.
- A filter that raises is reported, counts as false, and the event goes on to the next filter.
- A filter object deleted by Qt, or collected by Python, leaves the registry, as Qt drops a deleted filter.

A filter is any object whose class defines ``eventFilter(watched, event)``. One that takes a fourth
``kind`` parameter receives the type already read, so it never converts it again.

The registry lives on the application object, so every copy of this module (package or flat import path)
shares it.
"""

import sys
import traceback
import weakref

_ATTR = "_foamcad_event_dispatch"
OBJECT_NAME = "FoamCADEventDispatch"
_CLASSES = {}  # one class per QObject base (BUG-204), keyed so a test double never stands in for Qt


class _Entry:
    __slots__ = ("ref", "func", "types", "with_kind", "live", "name", "__weakref__")

    def __init__(self, obj, types, forget):
        func = getattr(type(obj), "eventFilter")
        code = getattr(func, "__code__", None)
        self.func = func
        self.with_kind = code is not None and code.co_argcount >= 4
        self.types = frozenset(int(kind) for kind in types)
        self.live = True
        self.name = type(obj).__qualname__
        me = weakref.ref(self)

        def gone(*_args):
            entry = me()
            if entry is not None:
                forget(entry)

        try:
            self.ref = weakref.ref(obj, gone)
        except TypeError:  # not weak-referenceable: held until removed
            self.ref = lambda obj=obj: obj
        destroyed = getattr(obj, "destroyed", None)
        if destroyed is not None:
            try:
                destroyed.connect(gone)  # Qt deleted the filter (its parent went): Qt would drop it too
            except Exception:  # noqa: BLE001 - not a live Qt signal (test doubles)
                pass


class Registry:
    """The filters, newest first, and for each event type the tuple of filters to call."""

    def __init__(self):
        self.entries = []
        self.table = {}  # int(QEvent.Type) -> tuple of _Entry, newest first; mutated in place, never replaced

    def add(self, obj, types):
        self.remove(obj)
        entry = _Entry(obj, types, self._forget)
        self.entries.insert(0, entry)
        self._rebuild()
        return entry

    def remove(self, obj):
        for entry in list(self.entries):
            if entry.ref() is obj:
                self._forget(entry)
                return True
        return False

    def find(self, obj):
        return next((entry for entry in self.entries if entry.ref() is obj), None)

    def _forget(self, entry):
        entry.live = False
        if entry in self.entries:
            self.entries.remove(entry)
            self._rebuild()

    def _rebuild(self):
        table = {}
        for entry in self.entries:
            for kind in entry.types:
                table.setdefault(kind, []).append(entry)
        self.table.clear()
        self.table.update((kind, tuple(entries)) for kind, entries in table.items())

    def dispatch(self, watched, event, kind):
        entries = self.table.get(kind)
        if entries is None:
            return False
        return _call(entries, watched, event, kind)


def _call(entries, watched, event, kind):
    for entry in entries:
        if not entry.live:  # removed while this event was being dispatched
            continue
        obj = entry.ref()
        if obj is None:
            continue
        try:
            if entry.with_kind:
                taken = entry.func(obj, watched, event, kind)
            else:
                taken = entry.func(obj, watched, event)
        except Exception:  # noqa: BLE001 - as PySide does: report it, the filter counts as false, the event goes on
            sys.stderr.write("[FoamCAD] event filter {name}: {trace}".format(  # i18n-ok: diagnostic
                name=entry.name, trace=traceback.format_exc(limit=4)))
            continue
        if taken:
            return True
    return False


def _shiboken():
    for name in ("shiboken6", "shiboken2"):
        try:
            return __import__(name)
        except ImportError:
            continue
    return None


def rewrap(watched, base):
    """BUG-2675: the live object behind a stale wrapper that Qt hands a filter as `watched`, or None.

    PySide keeps the wrapper of a ``QLayout.itemAt()`` result (a QWidgetItem) alive, even when it was only a
    temporary. When the widget goes, Qt deletes the item without telling PySide, so the wrapper stays
    registered at that address. A QObject that Qt later allocates at the same address (a QWidgetWindow, seen
    on Show) then reaches Python as the old QWidgetItem wrapper, which has no QObject methods. The cause is
    in PySide's wrapper map, not in a filter; this is the one place every FoamCAD filter goes through, so the
    stale wrapper is dropped here and the address wrapped again as `base`. Filters keep their isinstance
    guards for objects that cannot be recovered.
    """
    if isinstance(watched, base):
        return watched
    shiboken = _shiboken()
    if shiboken is None:
        return None
    try:
        address = shiboken.getCppPointer(watched)[0]
        shiboken.invalidate(watched)
        real = shiboken.wrapInstance(address, base)
    except Exception:  # noqa: BLE001 - not a shiboken wrapper, or nothing to wrap
        return None
    return real if isinstance(real, base) else None


_STALE = {"reported": False}


def _stale_error():
    """BUG-3911: an error a native call left set surfaced at ``event.type()``; leave the event to Qt.

    Both BUG-3911 crash reports show ``RuntimeError: Unknown file exception happened`` (a
    default-constructed Base::FileException) pending before the filter ran, so the first call
    into Python, ``event.type()``, raised SystemError. Raising out of the application filter
    sent it to the crash reporter. The exception is consumed here (which clears the stale
    error) and reported once per process.
    """
    if not _STALE["reported"]:
        _STALE["reported"] = True
        sys.stderr.write("[FoamCAD] event filter: a stale native error was cleared: {trace}".format(  # i18n-ok: diagnostic
            trace=traceback.format_exc(limit=2)))
    return False


def _filter_class():
    try:
        from PySide import QtCore  # noqa: PLC0415
    except ImportError:  # pragma: no cover - outside FoamCAD
        from PySide6 import QtCore  # noqa: PLC0415
    cls = _CLASSES.get(QtCore.QObject)
    if cls is None:

        class EventDispatch(QtCore.QObject):
            table = None

            def eventFilter(self, watched, event):  # noqa: N802 - Qt API
                try:
                    kind = event.type()  # the one enum conversion per event
                except Exception:  # noqa: BLE001 - BUG-3911, see _stale_error
                    return _stale_error()
                entries = self.table.get(kind)
                if entries is None:
                    return False
                if not isinstance(watched, QtCore.QObject):
                    watched = rewrap(watched, QtCore.QObject)  # BUG-2675: a stale QWidgetItem wrapper
                    if watched is None:
                        return False
                return _call(entries, watched, event, kind)

        cls = _CLASSES[QtCore.QObject] = EventDispatch
    return cls


def registry(app, create=True):
    """The application's registry; with *create*, install the dispatcher on first use."""
    if app is None:
        return None
    reg = getattr(app, _ATTR, None)
    if reg is None and create:
        reg = Registry()
        flt = _filter_class()(app)
        flt.table = reg.table
        try:
            flt.setObjectName(OBJECT_NAME)
        except Exception:  # noqa: BLE001 - test doubles
            pass
        app.installEventFilter(flt)
        reg.filter = flt
        setattr(app, _ATTR, reg)
    return reg


def install(app, obj, types):
    """Register *obj* (its class's eventFilter) for the event *types*, in front of earlier filters."""
    reg = registry(app)
    if reg is None:
        return None
    return reg.add(obj, types)


def remove(app, obj):
    """Unregister *obj*; True if it was registered."""
    reg = registry(app, create=False)
    return bool(reg is not None and reg.remove(obj))


def installed(app, obj):
    reg = registry(app, create=False)
    return reg is not None and reg.find(obj) is not None
