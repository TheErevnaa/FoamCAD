# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-630: the native model tree explains a held feature on hover.

The Structure dock hosts FoamCAD's own Gui::TreeWidget. This installs one event filter on its viewport so a
row whose feature is rolled back, suppressed, in error or blocked shows the same tooltip the Feature Browser
dock shows (`tree_state.tooltip`: the failing reason and the upstream cause). The tree owns its items, icons
and delegate, so an icon set from here would be overwritten at FoamCAD's next refresh; instead the same filter
lets the tree paint and then draws the Feature Browser's stock state icon (`tree_state.state_icon_key`, via
`icon_map`) as a small overlay on the row's icon, like FoamCAD's own error/recompute overlays (wave E E9).
"""

from __future__ import annotations

import time

import FoamApp
import FoamGui

from . import tree_state


def tooltip_for(document, label: str) -> str:
    """The state tooltip for the feature labelled *label* in *document*, '' when it is healthy or unknown."""
    if document is None or not label:
        return ""
    from .commands import session_if_ready  # noqa: PLC0415

    matches = document.getObjectsByLabel(label)
    facade = session_if_ready(document) if matches else None
    if facade is None:  # BUG-4523: no tooltip while its history restores in slices
        return ""
    model = facade.feature_tree()
    node = model.get(matches[0].Name)
    return tree_state.tooltip(node, model) if node is not None else ""


def states_for(document) -> dict:
    """``{label: state}`` for every held feature of *document* (rolled back, suppressed, in error, blocked)."""
    if document is None:
        return {}
    from .commands import session  # noqa: PLC0415

    model = session(document).feature_tree()
    states = {(n.label or n.name): n.state for n in model.nodes if tree_state.state_icon_key(n.state)}
    from . import job_host  # noqa: PLC0415

    for label in job_host.busy_labels(document):  # a held feature keeps its own state; a busy one shows the job
        states.setdefault(label, "busy")
    return states


#: M4P-B: bumped by every document signal after which a feature's held / error state can differ (recompute, object
#: created or deleted, transaction committed or aborted, undo, redo). The state cache is valid until this, the
#: history hold generation or the undo / redo counters move, so a click storm no longer rebuilds the feature tree
#: (2,000 bodies: ~50 ms once a second inside a click; 10,000: ~4 s) just because a timer ran out.
_TOUCH = [0]
#: Safety net for a change that raises none of those signals: the cache is dropped after at least this long.
MIN_HOLD_S = 60.0


def state_key(document) -> tuple:
    """What the cached states of *document* depend on; a new key means rebuild."""
    try:
        from foamcad.cad import history  # noqa: PLC0415

        generation = history._GENERATION[0]
    except Exception:  # noqa: BLE001 - no history module: fall back to the signals alone
        generation = 0
    from . import job_host  # noqa: PLC0415

    return (_TOUCH[0], generation, getattr(document, "UndoCount", 0), getattr(document, "RedoCount", 0),
            job_host.GENERATION[0])


def restoring(document) -> bool:
    """BUG-4496: *document* is still being read. Each object a stepped open creates moves the key, so every repaint
    of its progress bar rebuilt the feature tree of the half-read document (25-97 ms per open slice on BP4)."""
    try:
        stepped = getattr(document, "isRestoringStepped", None)
        return bool(getattr(document, "Restoring", False)) or bool(stepped is not None and stepped())
    except Exception:  # noqa: BLE001 - a closed document is not being read
        return False


def cache_valid(hit, key, now: float) -> bool:
    """*hit* is ``(time built, states, seconds to keep, key)``; valid while the key holds and the hold has not run out."""
    return hit is not None and hit[3] == key and now - hit[0] <= hit[2]


def built_entry(build, key, clock=time.monotonic) -> tuple:
    """A cache entry for the states *build* returns. BUG-1403: stamped after the build, so a build longer than the
    hold (10,000 occurrences: ~4 s) is not stale on arrival. M4P-B: the hold is a safety net; the key says when."""
    start = clock()
    states = build()
    end = clock()
    return (end, states, max(MIN_HOLD_S, 50.0 * (end - start)), key)


class _TouchObserver:
    """App document observer: any signal that can change a held / error state invalidates the cached states."""

    def _touch(self, *_args):
        _TOUCH[0] += 1

    slotRecomputedDocument = slotCreatedObject = slotDeletedObject = _touch  # noqa: N815 - FoamCAD API
    slotCommitTransaction = slotAbortTransaction = slotUndoDocument = slotRedoDocument = _touch  # noqa: N815
    slotDeletedDocument = slotFinishRestoreDocument = _touch  # noqa: N815


_OBSERVER = [None]


def _document_of(item):
    while item.parent() is not None:
        item = item.parent()
    return _document_named(item.text(0))


def _document_named(text):
    for name, document in FoamApp.listDocuments().items():
        if text in (name, document.Label) or text.startswith((name, document.Label)):
            return document
    return FoamApp.ActiveDocument


def install(tree):  # pragma: no cover - requires a GUI session
    """Attach the tooltip filter to the native tree's viewport (idempotent)."""
    from PySide6 import QtCore, QtWidgets  # noqa: PLC0415

    viewport = tree.viewport()
    if getattr(viewport, "_foamcad_state_tips", None) is not None:
        return viewport._foamcad_state_tips
    if _OBSERVER[0] is None:
        _OBSERVER[0] = _TouchObserver()
        FoamApp.addDocumentObserver(_OBSERVER[0])

    class _Tips(QtCore.QObject):
        inside = False
        cache: dict = {}  # document name -> (time built, {label: state}, seconds to keep)
        last_overlays: list = []  # (label, state) drawn by the last paint; read by the GUI check
        last_error = ""

        def _states(self, document):
            if restoring(document):  # BUG-4496: no held states until it is open; the next paint after builds them
                return {}
            from .commands import session_if_ready  # noqa: PLC0415

            if session_if_ready(document, then=viewport.update) is None:
                return {}  # BUG-4523: its history is restoring in slices; the paint after it builds the states
            hit = self.cache.get(document.Name)
            key = state_key(document)
            if not cache_valid(hit, key, time.monotonic()):  # paint is frequent; the tree is not free
                hit = self.cache[document.Name] = built_entry(lambda: states_for(document), key)  # BUG-1403
            return hit[1]

        def _overlay(self, watched):
            from PySide6 import QtGui  # noqa: PLC0415
            from . import icon_cache as _icon_cache  # noqa: PLC0415

            # Model indexes, not QTreeWidgetItem wrappers: FoamCAD rebuilds its items, and a PySide wrapper of
            # a rebuilt item raises "already deleted" mid-paint.
            drawn = []
            painter = None
            index = tree.indexAt(QtCore.QPoint(4, 4))
            height = watched.height()
            while index.isValid():
                rect = tree.visualRect(index)
                if rect.top() > height:
                    break
                if index.parent().isValid():
                    top = index
                    while top.parent().isValid():
                        top = top.parent()
                    label = str(index.data() or "")
                    document = _document_named(str(top.data() or ""))
                    state = self._states(document).get(label) if document is not None else None
                    key = tree_state.state_icon_key(state) if state else None
                    if key:
                        if painter is None:
                            painter = QtGui.QPainter(watched)
                        size = max(8, rect.height() // 2)
                        icon = _icon_cache.get(key)
                        icon.paint(painter, QtCore.QRect(rect.left(), rect.bottom() - size + 1, size, size))
                        drawn.append((label, state))
                index = tree.indexBelow(index)
            if painter is not None:
                painter.end()
            self.last_overlays[:] = drawn

        def eventFilter(self, watched, event):  # noqa: N802 - Qt API
            if event.type() == QtCore.QEvent.Paint and not self.inside:
                self.inside = True
                try:
                    QtCore.QCoreApplication.sendEvent(watched, event)  # the tree paints first
                finally:
                    self.inside = False
                try:
                    self._overlay(watched)
                    self.last_error = ""
                except Exception as exc:  # noqa: BLE001 - an overlay must never break the tree
                    self.last_error = repr(exc)
                return True
            if event.type() != QtCore.QEvent.ToolTip:
                return False
            item = tree.itemAt(event.pos())
            text = ""
            if item is not None and item.parent() is not None:
                try:
                    text = tooltip_for(_document_of(item), item.text(0))
                except Exception:  # noqa: BLE001 - a tooltip must never break the tree
                    text = ""
            if not text:
                return False
            QtWidgets.QToolTip.showText(event.globalPos(), text, tree)
            return True

    tips = _Tips(viewport)
    tips.setObjectName("FoamCADNativeTreeStateTips")
    viewport.installEventFilter(tips)
    viewport._foamcad_state_tips = tips
    return tips
