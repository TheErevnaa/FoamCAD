# SPDX-License-Identifier: LGPL-2.1-or-later
"""F8 "Publish to FoamMesh": save, read the hand-off validation, hand the file over (spec sections 3 F8 and 6).

1. Ask ``PUB.FOAMMESH_SECTION`` (``dry_run``) for ``{handoff, validation}`` of the model as it would be saved.
2. A blocking finding: show it and stop, without saving. A save writes the ``FoamMesh/`` section (F10), so saving
   here would replace a section FoamMesh opens with a failed one (FC-5); the file on disk is left as it was.
3. Otherwise save by the normal path (Std_Save; Std_SaveAs when it was never saved). Ctrl+S itself is never blocked
   by a check.
4. Then ``PUB.FOAMMESH_HANDOVER`` (``{path}``) runs ``FoamMesh.exe --import <path>`` and its message is shown
   (way A; when FoamMesh is not found the message says to open the file with File > Import, way B).

No decision is made here: the operations decide, this sequences them and words the outcome.
"""

from __future__ import annotations

import FoamApp
import FoamGui

try:
    from . import foammesh_model as model
    from .family_async import call
    from .i18n import tr
    from .statusbar import user_error, user_message, user_warning
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import foammesh_model as model  # type: ignore[no-redef]
    from family_async import call  # type: ignore[no-redef]
    from i18n import tr  # type: ignore[no-redef]
    from statusbar import user_error, user_message, user_warning  # type: ignore[no-redef]

TITLE = "Publish to FoamMesh"
#: Poll period and limit while a background save is in flight (the save driver's own limits are 120 s + 240 s).
POLL_MS = 200
POLL_LIMIT_S = 400.0


def start_detached(args, cwd):  # pragma: no cover - GUI
    """`foamcad.publish.foammesh_handover.LAUNCHER`: start ``args[0]`` with ``args[1:]`` detached in *cwd*."""
    QtCore, _QtGui = _qt()
    started = QtCore.QProcess.startDetached(str(args[0]), [str(a) for a in args[1:]], str(cwd))
    if not (started[0] if isinstance(started, tuple) else started):
        raise OSError(f"{args[0]} could not be started")


def _qt():
    from PySide import QtCore, QtGui  # noqa: PLC0415 - FoamCAD's Qt shim

    return QtCore, QtGui


def _commands():
    try:
        from . import commands  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        import commands  # type: ignore[no-redef]  # noqa: PLC0415
    return commands


#: objectName of the outcome box; it is non-modal, so a script or harness never blocks on it.
OUTCOME_NAME = "FoamCADFoamMeshOutcome"
#: The open outcome box (kept so Qt does not collect it), or None.
_BOX = [None]


def show_message(kind, text, detail=""):  # pragma: no cover - GUI
    """One non-modal box for the outcome; ``kind`` is "info" | "warning" | "error"."""
    _QtCore, QtGui = _qt()
    old = _BOX[0]
    if old is not None:
        try:
            old.close()
        except RuntimeError:
            pass
    box = QtGui.QMessageBox(FoamGui.getMainWindow())
    box.setObjectName(OUTCOME_NAME)
    box.setModal(False)
    box.setWindowTitle(tr(TITLE))
    box.setIcon({"info": QtGui.QMessageBox.Information, "warning": QtGui.QMessageBox.Warning}.get(
        kind, QtGui.QMessageBox.Critical))
    box.setText(text)
    if detail:
        box.setDetailedText(detail)
        box.setInformativeText(detail if len(detail) < 600 else detail[:600] + " ...")
    box.setStandardButtons(QtGui.QMessageBox.Ok)
    box.finished.connect(lambda _r: box.deleteLater())
    _BOX[0] = box
    box.show()


#: The last outcome, for the live check: ("blocked" | "sent" | "saved" | "not_saved" | "refused", text).
LAST = [None]


def _finish(state, kind, text, detail=""):
    LAST[0] = (state, text)
    (user_message if kind == "info" else user_warning if kind == "warning" else user_error)(
        "[FoamCAD] %s: %s\n" % (tr(TITLE), text))
    show_message(kind, text, detail)


def publish_to_foammesh():  # pragma: no cover - requires a GUI session
    doc = FoamApp.ActiveDocument
    if doc is None:
        user_error(tr("[FoamCAD] Publish to FoamMesh: open a document first\n"))
        return
    reason = model.unavailable(_commands().session(doc), model.SECTION, model.HANDOVER)
    if reason:
        _finish("refused", "error", reason)
        return
    _validate(doc)


def _save_then(doc, then):  # pragma: no cover - requires a GUI session
    """Save by the normal path, then call ``then()`` once the (possibly background) save has finished."""
    QtCore, _QtGui = _qt()
    try:
        from .native_tasks import run_command  # noqa: PLC0415 - the one broker for native commands (P7-NAT)
    except ImportError:  # pragma: no cover
        from native_tasks import run_command  # type: ignore[no-redef]  # noqa: PLC0415
    run_command("Std_Save" if str(getattr(doc, "FileName", "") or "") else "Std_SaveAs")
    if not str(getattr(doc, "FileName", "") or ""):
        _finish("not_saved", "warning", tr("The document was not saved (Save As was cancelled); nothing was sent."))
        return
    try:
        from .save_driver import driver  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from save_driver import driver  # type: ignore[no-redef]  # noqa: PLC0415
    waited = [0.0]

    def poll():
        if doc.Name in driver().jobs:  # a worker save is still writing the file
            waited[0] += POLL_MS / 1000.0
            if waited[0] > POLL_LIMIT_S:
                _finish("not_saved", "warning", tr("The save has not finished; nothing was sent. "
                                                   "Publish again when the save is done."))
                return
            QtCore.QTimer.singleShot(POLL_MS, poll)
            return
        gui_doc = FoamGui.getDocument(doc.Name)
        if getattr(gui_doc, "Modified", False):
            _finish("not_saved", "warning", tr("The document still has unsaved changes (the save failed or the "
                                               "model changed while it ran); nothing was sent."))
            return
        then()

    QtCore.QTimer.singleShot(0, poll)


def _validate(doc):  # pragma: no cover - requires a GUI session
    from foamcad.facade import ExecutionMode  # noqa: PLC0415

    def done(result):
        payload = model.find_payload(result, "validation", "handoff")
        if payload is None:
            _finish("refused", "error", tr("The hand-off check could not be read; nothing was sent."),
                    model.result_message(result))
            return
        decision, lines = model.publish_decision(model.validation_of(payload))
        if decision == "block":
            _finish("blocked", "warning",
                    tr("Not sent to FoamMesh, and not saved: {n} finding(s) block the hand-over. The file on disk "
                       "is unchanged. Fix them (the Pairs panel lists failed or stale pairs) and publish "
                       "again.").format(n=len(lines)),
                    "\n".join(lines))
            return
        _save_then(doc, lambda: _handover(str(doc.FileName), lines))

    call(_commands().invoke, model.SECTION, done, mode=ExecutionMode.DRY_RUN, dry_run=True)


def _handover(path, warnings):  # pragma: no cover - requires a GUI session
    def done(result):
        payload = model.find_payload(result, "launched", "message") or {}
        if not payload and not getattr(result, "succeeded", False):
            _finish("refused", "error", tr("The hand-over failed; the file is saved."), model.result_message(result))
            return
        text = model.handover_text(payload, path)
        _finish("sent" if payload.get("launched") else "saved", "info", text, "\n".join(warnings))

    call(_commands().invoke, model.HANDOVER, done, path=path)
