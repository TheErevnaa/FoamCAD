# SPDX-License-Identifier: LGPL-2.1-or-later
"""Icon pre-cache (PLAN-019 section 5 rule 3, BUG-1761).

The BUG-1761 hang stack is ``QDockWidget::paintEvent -> QProxyStyle::drawControl -> QCommonStyle::subElementRect
-> QIcon::actualSize -> QPixmapIconEngine::bestMatch -> QImageReader::supportsOption -> QFactoryLoader::instance``:
an icon decoded at paint time takes the image-plugin factory mutex on the GUI thread. This module moves every
decode out of the paint path: ``warm()`` runs once, before the ribbon is built, and primes the plugin factory,
the stylesheet's ``transparent.svg`` and every ``icon_map.ICON_MAP`` key at 16, 24 and 32 px; ``get(key)`` then
hands every widget the same ``QIcon`` object, so nothing creates (and later decodes) a fresh one per update.
Stock icons only; nothing here creates artwork.

GUI thread only (a ``QIcon`` is not a cross-thread object).
"""
from __future__ import annotations

import gc
import os
import time

try:
    from .icon_map import ICON_MAP, icon_path
except ImportError:  # pragma: no cover - FoamCAD's flat module path (minibar.py)
    from icon_map import ICON_MAP, icon_path  # type: ignore[no-redef]

SIZES = (16, 24, 32)
_CACHE: dict = {}
_STATS: dict = {}
_IDLE = [None]
SLICE_MS = 4.0
#: BUG-4500: while the display pipeline has work, the warm skips turns and looks again after ``YIELD_MS``.
YIELD_MS = 20
#: BUG-4500 (lane H run 6k): one slice per ``GAP_MS`` timer turn, not back to back. A zero-interval timer ran slice
#: after slice with no heartbeat in between: 17-33 ms GUI turns, 2-3.7 % of the gate's idle-baseline ticks.
GAP_MS = 20
#: BUG-4500 (lead, after run 6n-lead on NVIDIA): after the display pipeline drains, the warm waits this long before its
#: next slice, so a slice does not land among the drain's own turns at the end of a cold show.
DRAIN_QUIET_S = 0.3


def _qt():
    from PySide6 import QtCore, QtGui  # noqa: PLC0415 - GUI host only

    return QtCore, QtGui


def get(key):
    """The cached ``QIcon`` for a stock icon key, or for an extension's absolute SVG/PNG path."""
    _, QtGui = _qt()
    if not key:
        return QtGui.QIcon()
    icon = _CACHE.get(key)
    if icon is None:
        icon = _CACHE[key] = QtGui.QIcon(key if os.path.isabs(key) else icon_path(key))
    return icon


def get_file(path):
    """The cached ``QIcon`` for a file path or Qt resource name that is not a stock key (a command's ``pixmap``)."""
    _, QtGui = _qt()
    if not path:
        return QtGui.QIcon()
    icon = _CACHE.get(("file", path))
    if icon is None:
        icon = _CACHE[("file", path)] = QtGui.QIcon(path)
    return icon


#: BUG-4389: threads that open the stock icon files ahead of the ribbon; evidence: (files, bytes, s) per run.
PREFETCH_THREADS = 8
PREFETCHED: list = []
_PREFETCH = [None]


def icon_files() -> list:
    """The stock icon files ``get`` will open (a Qt resource path, ":/...", is in memory and left out)."""
    paths = []
    for key in ICON_MAP:
        try:
            path = icon_path(key)
        except KeyError:  # pragma: no cover - ICON_MAP keys always resolve
            continue
        if not path.startswith(":") and path not in paths:
            paths.append(path)
    return paths


def _read_all(paths) -> tuple:
    files = size = 0
    for path in paths:
        try:
            with open(path, "rb") as handle:
                size += len(handle.read())
            files += 1
        except OSError:
            continue
    return files, size


def prefetch_files(paths=None):
    """BUG-4389: open and read every stock icon file on background threads, once, as early in start-up as possible.

    ``QIcon(path)`` of an SVG builds a ``QSvgRenderer`` from the file at once (``QSvgIconEngine::addFile``). The
    ribbon creates about 600 of them on the GUI thread inside ``QSplashScreen::finish``: cold, each file open waited
    on the disk and the virus scan (``NtCreateFile``), a 5 s hang on every launch (hang-29556 on ERE-3; 5.3 s cold
    against 0.3 s warm measured here). Read once here, the same opens are served from the cache. Nothing is decoded
    and no Qt object is made off the GUI thread; the icons look exactly as before. Returns the threads."""
    if _PREFETCH[0] is not None:
        return _PREFETCH[0]
    import threading  # noqa: PLC0415

    paths = list(icon_files() if paths is None else paths)
    began, totals, lock = time.perf_counter(), [0, 0], threading.Lock()
    left = [PREFETCH_THREADS]

    def run(share):
        files, size = _read_all(share)
        with lock:
            totals[0] += files
            totals[1] += size
            left[0] -= 1
            if not left[0]:
                PREFETCHED.append((totals[0], totals[1], round(time.perf_counter() - began, 3)))

    threads = [threading.Thread(target=run, args=(paths[index::PREFETCH_THREADS],), daemon=True,
                                name="foamcad-icon-prefetch-%d" % index) for index in range(PREFETCH_THREADS)]
    for thread in threads:
        thread.start()
    _PREFETCH[0] = threads
    return threads


def _stylesheet_transparent():
    """Paths of the stylesheet's ``transparent.svg`` (FreeCAD.qss titlebar-close-icon / titlebar-normal-icon)."""
    QtCore, _ = _qt()
    found = []
    for base in QtCore.QDir.searchPaths("qss"):
        for sub in ("", "overlay/icons", "images_classic", "images_dark-light"):
            candidate = os.path.join(base, sub, "transparent.svg")
            if os.path.isfile(candidate) and candidate not in found:
                found.append(candidate)
    return found


def warm():
    """Synchronous part, before the ribbon: the image-format plugin factory and the stylesheet's ``transparent.svg``
    (the factory mutex of the BUG-1761 stack). The 580 stock icons follow in ``start_idle_warm`` slices."""
    QtCore, QtGui = _qt()
    started = time.perf_counter()
    formats = len(QtGui.QImageReader.supportedImageFormats())  # loads the image-format plugin factory
    for path in _stylesheet_transparent():
        icon = get_file(path)
        for size in SIZES:
            icon.pixmap(QtCore.QSize(size, size))
    _STATS.clear()
    _STATS.update(formats=formats, sync_ms=round((time.perf_counter() - started) * 1000.0, 1), keys=0,
                  idle_done=False, slices=0, max_slice_ms=0.0, idle_ms=0.0)
    return dict(_STATS)


def warm_step(state, budget_ms=SLICE_MS):
    """Prime icons from ``state`` (an iterator over ``ICON_MAP`` keys, or over (key, size) pairs: BUG-4500, one
    size per step, so a slice ends after one size's decode) for at most ``budget_ms``; True when done."""
    QtCore, _ = _qt()
    begun = time.perf_counter()
    done = True
    for item in state:
        item_begun = time.perf_counter()
        key, sizes = (item, SIZES) if isinstance(item, str) else (item[0], (item[1],))
        try:
            icon = get(key)
        except KeyError:  # pragma: no cover - ICON_MAP keys always resolve
            continue
        for size in sizes:
            icon.pixmap(QtCore.QSize(size, size))
        if sizes[-1] == SIZES[-1]:
            _STATS["keys"] = _STATS.get("keys", 0) + 1
        now = time.perf_counter()
        if (2 * now - begun - item_begun) * 1000.0 >= budget_ms:  # BUG-4500: the next item, as long, would overrun
            done = False
            break
    spent = (time.perf_counter() - begun) * 1000.0
    _STATS["slices"] = _STATS.get("slices", 0) + 1
    _STATS["max_slice_ms"] = round(max(_STATS.get("max_slice_ms", 0.0), spent), 1)
    _STATS["idle_ms"] = round(_STATS.get("idle_ms", 0.0) + spent, 1)
    _STATS["idle_done"] = done
    return done


def _display_pending():
    """BUG-4500: True while the async display pipeline is building or queuing a mesh (a slice then shares its turn)."""
    try:
        import PartGui  # noqa: PLC0415 - GUI host only

        stats = PartGui.displayStats()
        return stats.get("pending", 0) + stats.get("adopting", 0) > 0
    except Exception:
        return False


def start_idle_warm(window=None):
    """Prime every ``ICON_MAP`` key at ``SIZES`` in ``SLICE_MS`` slices, one per ``GAP_MS`` Coarse ``QTimer`` turn, once
    ``window`` (the main window) is visible. No ``processEvents``; ``get`` stays lazy, so a ribbon built earlier is fine."""
    QtCore, _ = _qt()
    state = iter([(key, size) for key in ICON_MAP for size in SIZES])
    settled = [False]
    last_busy = [float("-inf")]
    timer = QtCore.QTimer()
    timer.setTimerType(QtCore.Qt.CoarseTimer)
    timer.setInterval(0)

    def tick():
        if window is not None and not window.isVisible():
            timer.setInterval(250)  # not shown yet: poll slowly
            return
        now = time.perf_counter()
        if _display_pending():
            last_busy[0] = now
            timer.setInterval(YIELD_MS)
            return
        if now - last_busy[0] < DRAIN_QUIET_S:
            timer.setInterval(YIELD_MS)
            return
        timer.setInterval(GAP_MS)
        if not settled[0]:  # first visible turn: the startup heap is built, the user has not started anything
            settled[0] = True
            settle_gc()
            return
        if warm_step(state):
            timer.stop()

    timer.timeout.connect(tick)
    timer.start()
    _IDLE[0] = timer  # keep it alive
    return timer


def settle_gc():
    """Once the window is shown: collect, then ``gc.freeze()`` the startup heap (BUG-2192).

    A full cyclic collection over the ~150k startup objects (modules, functions, Qt wrappers) costs ~225 ms and fires
    at an allocation-count threshold, i.e. in the middle of whatever the user is doing: a feature-tree rebuild, a ribbon
    refresh, an event-loop turn. Those objects live as long as the process, so the one collection is paid here, at
    idle, and they move to the permanent generation: a later full collection then costs ~20 ms. Objects that die
    afterwards are still freed by reference counting. ``FOAMCAD_GC_FREEZE=0`` opts out. Returns the cost in ms."""
    if os.environ.get("FOAMCAD_GC_FREEZE", "") == "0":
        return 0.0
    started = time.perf_counter()
    gc.collect()
    gc.freeze()
    spent = round((time.perf_counter() - started) * 1000.0, 1)
    _STATS["gc_freeze_ms"] = spent
    _STATS["gc_frozen"] = gc.get_freeze_count()
    return spent


def stats():
    return dict(_STATS)
