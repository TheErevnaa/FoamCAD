# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-3-10: the Length of a pad or pocket that ends at a body cannot be typed.

The length follows from the body, so a typed one would be undone by the next edit. CAD.FEATURE.SET refuses it; this
module covers the two stock places that write the property themselves: the property editor shows it read-only, and the
Pad and Pocket panels hold their Length box (with its handle in the view) at the value. Both give the reason in the
tooltip. ``FollowBody`` false gives the length back, and Undo and Redo keep up.
"""

from __future__ import annotations

import FoamApp
import FoamGui
from PySide import QtCore, QtWidgets

from foamcad.cad.handlers import objects_tagged
from foamcad.cad.solid_edit import length_follows, lock_length

try:
    from .i18n import kernel_words
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words  # type: ignore[no-redef]

TAG = "FoamUpToBody"
_EDITOR = "Gui::PropertyEditor::PropertyEditor"  # i18n-ok: a class name
_TOOLTIPS = []


def _tagged(doc):
    return [obj for obj in objects_tagged(doc, (TAG,)) if hasattr(obj, "Length")]


def refresh(doc) -> None:
    """Lock or release the Length of every pad and pocket of *doc* made up to a body."""
    found = _tagged(doc)
    for obj in found:
        lock_length(obj)
    if found:
        _watch_editors()


def _watch_editors() -> None:
    """Have the property editors ask `_Reasons` for a tooltip first; only once a document holds such a pad."""
    if not _TOOLTIPS:
        _TOOLTIPS.append(_Reasons(FoamGui.getMainWindow()))
    for view in FoamGui.getMainWindow().findChildren(QtWidgets.QTreeView):
        if view.metaObject().className() == _EDITOR:
            view.viewport().removeEventFilter(_TOOLTIPS[0])
            view.viewport().installEventFilter(_TOOLTIPS[0])


def _refresh_named(name) -> None:
    doc = FoamApp.listDocuments().get(name)
    if doc is not None:
        refresh(doc)


class _Reasons(QtCore.QObject):
    """The tooltip of the locked Length row; the editor's own text there is one text for every pad."""

    def eventFilter(self, viewport, event):  # noqa: N802 - Qt API
        if event.type() != QtCore.QEvent.ToolTip:
            return False
        view = viewport.parent()
        text = row_reason(view, view.indexAt(event.pos()))
        if text:
            QtWidgets.QToolTip.showText(event.globalPos(), text, viewport)
        return bool(text)


def row_reason(view, index) -> str:
    """Why the property on the editor's row *index* is locked, or ""."""
    if not index.isValid():
        return ""
    name = str(index.sibling(index.row(), 0).data(QtCore.Qt.ToolTipRole) or "")
    if "Name: Length" not in name.splitlines():
        return ""
    picked = FoamGui.Selection.getSelection()
    return kernel_words(length_follows(picked[0])) if len(picked) == 1 and hasattr(picked[0], TAG) else ""


def hold_panel(obj) -> bool:
    """Hold the Length box of the open stock panel of *obj* at its value; False when there is none to hold."""
    text = length_follows(obj)
    if not text:
        return False
    for box in FoamGui.getMainWindow().findChildren(QtWidgets.QAbstractSpinBox, "lengthEdit"):
        value = float(obj.Length.Value)
        box.setProperty("minimum", value)  # the handle in the view writes to the box, whatever its read-only flag
        box.setProperty("maximum", value)
        box.setReadOnly(True)
        box.setToolTip(kernel_words(text))
        return True
    return False


class _Documents:
    def slotCreatedDocument(self, document):  # noqa: N802 - FoamCAD API; no restore-finished slot reaches Python
        from .scene_fx import nodes  # noqa: PLC0415

        name = document.Name
        QtCore.QTimer.singleShot(0, lambda: nodes.when_read(name, refresh))

    def slotChangedObject(self, obj, prop):  # noqa: N802 - FoamCAD API
        if prop == TAG:
            _later(obj.Document)

    def slotDeletedObject(self, obj):  # noqa: N802 - FoamCAD API
        _later(obj.Document)

    def slotUndoDocument(self, document):  # noqa: N802 - FoamCAD API
        _later(document)

    slotRedoDocument = slotUndoDocument


_PENDING = set()


def _later(document) -> None:
    name = document.Name
    if name in _PENDING:
        return
    _PENDING.add(name)

    def run():
        _PENDING.discard(name)
        _refresh_named(name)

    QtCore.QTimer.singleShot(0, run)


class _Edits:
    def slotInEdit(self, view_object):  # noqa: N802 - FoamCAD API
        obj = getattr(view_object, "Object", None)
        if hasattr(obj, TAG):
            document, name = obj.Document.Name, obj.Name

            def hold():
                doc = FoamApp.listDocuments().get(document)
                found = doc.getObject(name) if doc is not None else None
                if found is not None:
                    hold_panel(found)

            QtCore.QTimer.singleShot(0, hold)


_OBSERVERS = []


def install() -> None:
    if not _OBSERVERS:
        _OBSERVERS.extend((_Documents(), _Edits()))
        FoamApp.addDocumentObserver(_OBSERVERS[0])
        FoamGui.addDocumentObserver(_OBSERVERS[1])
