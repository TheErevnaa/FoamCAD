# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-3-8: an opened file shows an earlier stage of a body together with the finished body.

Older versions left it visible after Roll Forward or Unsuppress. The file does not say whether the user wanted it, so
nothing is changed: a non-modal notice names it and offers to hide it (`foamcad.cad.history.left_shown`).
"""

from __future__ import annotations

import FoamApp
import FoamGui

from foamcad.cad import history

try:
    from .commands import invoke
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from commands import invoke  # type: ignore[no-redef]
    from i18n import kernel_words, tr  # type: ignore[no-redef]

#: Lines the notice shows; the button hides all.
ROWS = 5
_BOXES: list = []  # keep non-modal boxes alive


def offer(document):
    """Show the notice for *document*; returns the box, or None when nothing was left visible."""
    from PySide import QtWidgets  # noqa: PLC0415

    found = history.left_shown(document) if document.FileName else []
    if not found:
        return None
    name, bases = document.Name, [base.Name for base, _over in found]
    lines = [kernel_words(history.left_shown_text(base, over)) for base, over in found[:ROWS]]
    if len(found) > ROWS:
        lines.append(tr("... {count} more").format(count=len(found) - ROWS))
    box = QtWidgets.QMessageBox(FoamGui.getMainWindow())
    box.setObjectName("FoamCADLeftShown")
    box.setIcon(QtWidgets.QMessageBox.Information)
    box.setWindowTitle(document.Label)  # i18n-ok: the user's own name
    box.setText("\n".join(lines))  # i18n-ok: translated above
    box.setInformativeText(tr("Hide {names}?").format(names=", ".join(base.Label for base, _over in found[:ROWS])
                                                      + (", ..." if len(found) > ROWS else "")))
    hide = box.addButton(tr("Hide"), QtWidgets.QMessageBox.AcceptRole)
    box.addButton(tr("Not now"), QtWidgets.QMessageBox.RejectRole)
    box.setModal(False)

    def finished(_result):
        if box in _BOXES:
            _BOXES.remove(box)
        doc = FoamApp.listDocuments().get(name)
        if box.clickedButton() is not hide or doc is None:
            return
        left = [base for base in bases if doc.getObject(base) is not None]
        if left:
            FoamApp.setActiveDocument(name)
            invoke("CAD.VISIBILITY.SET", objects=left, visible=False)

    box.finished.connect(finished)
    _BOXES.append(box)
    box.show()
    return box


class _OpenObserver:
    def slotCreatedDocument(self, document):  # noqa: N802 - FoamCAD API; no restore-finished slot reaches Python
        from PySide import QtCore  # noqa: PLC0415

        from .scene_fx import nodes  # noqa: PLC0415

        name = document.Name
        QtCore.QTimer.singleShot(0, lambda: nodes.when_read(name, offer))


_OBSERVER = [None]


def install():
    if _OBSERVER[0] is None:
        _OBSERVER[0] = _OpenObserver()
        FoamApp.addDocumentObserver(_OBSERVER[0])
