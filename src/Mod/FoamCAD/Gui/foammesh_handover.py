# SPDX-License-Identifier: LGPL-2.1-or-later
"""F8 "Publish to FoamMesh": save, read the hand-off validation, hand the file over (spec sections 3 F8 and 6).

1. Ask ``PUB.FOAMMESH_SECTION`` (``dry_run``) for ``{handoff, validation}`` of the model as it would be saved.
2. A blocking finding: show it and stop, without saving. A save writes the ``FoamMesh/`` section (F10), so saving
   here would replace a section FoamMesh opens with a failed one (FC-5); the file on disk is left as it was.
3. Otherwise save by the normal path (Std_Save; Std_SaveAs when it was never saved). Ctrl+S itself is never blocked
   by a check.
4. Then ``PUB.FOAMMESH_HANDOVER`` (``{path}``). BUG-4887: inside Erevnaa.AI it asks Erevnaa.AI to open the file in
   FoamMesh's tab; the answer is waited for here on a timer. On its own it runs ``FoamMesh.exe --import <path>``;
   when FoamMesh is not found, a box asks for FoamMesh.exe, remembers it and opens the file with it (Cancel: the
   message says to open the file with File > Import).

No decision is made here: the operations decide, this sequences them and words the outcome.
"""

from __future__ import annotations

import os
import time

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
#: objectNames of the box that asks for FoamMesh.exe (non-modal too) and of its file dialog.
ASK_NAME = "FoamCADFoamMeshAsk"
PICK_NAME = "FoamCADFoamMeshPick"
#: The open box or file dialog (kept so Qt does not collect it), or None.
_BOX = [None]


def _replace(dialog):  # pragma: no cover - GUI
    """*dialog* takes the place of the one that is open, which goes without an outcome of its own."""
    old, _BOX[0] = _BOX[0], dialog
    if old is not None:
        try:
            old.blockSignals(True)
            old.close()
            old.deleteLater()
        except RuntimeError:  # Qt has deleted it
            pass


def _box(name):  # pragma: no cover - GUI
    _QtCore, QtGui = _qt()
    box = QtGui.QMessageBox(FoamGui.getMainWindow())
    box.setObjectName(name)
    box.setModal(False)
    box.setWindowTitle(tr(TITLE))
    return box


def show_message(kind, text, detail=""):  # pragma: no cover - GUI
    """One non-modal box for the outcome; ``kind`` is "info" | "warning" | "error"."""
    _QtCore, QtGui = _qt()
    box = _box(OUTCOME_NAME)
    box.setIcon({"info": QtGui.QMessageBox.Information, "warning": QtGui.QMessageBox.Warning}.get(
        kind, QtGui.QMessageBox.Critical))
    box.setText(text)
    if detail:
        box.setDetailedText(detail)
        box.setInformativeText(detail if len(detail) < 600 else detail[:600] + " ...")
    box.setStandardButtons(QtGui.QMessageBox.Ok)
    box.finished.connect(lambda _r: box.deleteLater())
    _replace(box)
    box.show()


#: The last outcome, for the live check: ("blocked" | "sent" | "saved" | "not_saved" | "refused", text), or
#: ("ask", text) while the box asks for FoamMesh.exe.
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
    _after_open_tool(lambda: _validate(doc))


def _after_open_tool(then):  # pragma: no cover - requires a GUI session
    """F-11-17: leave the open tool as every other tool of the ribbon does (its value on screen is applied), then call
    ``then()``. The save applied that value after the check, so the file was older than the window: nothing was sent.
    A value that is not applied (only Done applies it, or it was refused) stops the hand-over."""
    try:
        from . import options_host as host  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        import options_host as host  # type: ignore[no-redef]  # noqa: PLC0415
    QtCore, _QtGui = _qt()
    dock = host._find()
    leave = getattr(dock, "_foamcad_leave", None)
    left = leave("tool_switch") if leave is not None else "none"
    if left == "notice":
        _finish("refused", "error", tr("The value in the open tool is not applied, so nothing was sent. Press Done or "
                                       "Esc in its panel, then publish again."))
        return
    receipt = getattr(dock, "_foamcad_receipt", lambda: None)() if left in ("commit", "detach") else None
    if host.lifecycle.armed() is not None:
        host.lifecycle.disarm("Publish to FoamMesh", close_options=False)
    host._dispose_existing("cancel")  # its value is in the model, or it had none

    def go(*_args):
        result = _commands().receipt_result(receipt) if receipt is not None else None
        if result is not None and result.status.value not in ("COMMITTED", "REQUIRES_REVIEW"):  # not in the model
            _finish("refused", "error", host._result_text(result))
        else:
            then()

    if receipt is not None and not receipt.done:
        receipt.add_done_callback(lambda *_: QtCore.QTimer.singleShot(0, go))
    elif left == "commit":
        QtCore.QTimer.singleShot(0, go)
    else:
        go()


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
                       "is unchanged. Fix them and publish again.").format(n=len(lines)),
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
        if payload.get("request"):
            _await_answer(payload["request"], path, warnings)
        elif payload.get("not_found"):
            _ask_for_exe(payload, path, warnings)
        else:
            _handed_over(payload, path, warnings)

    call(_commands().invoke, model.HANDOVER, done, path=path)


def _handed_over(payload, path, warnings):  # pragma: no cover - requires a GUI session
    _finish("sent" if payload.get("launched") else "saved", "info", model.handover_text(payload, path),
            "\n".join(warnings))


def _await_answer(request, path, warnings):  # pragma: no cover - requires a GUI session
    """Inside Erevnaa.AI: look for its answer on a timer (the window stays free), at most `ANSWER_LIMIT_S`."""
    from foamcad.publish import foammesh_handover as app  # noqa: PLC0415

    QtCore, _QtGui = _qt()
    folder = os.environ[app.REQUESTS_ENV].strip()
    name, where = os.path.basename(path), os.path.abspath(path)
    detail = "\n".join(warnings)
    until = time.monotonic() + app.ANSWER_LIMIT_S
    user_message(tr("[FoamCAD] Asking Erevnaa.AI to open {name} in FoamMesh...\n").format(name=name))

    def poll():
        answer = app.read_answer(folder, request)
        if answer is None and time.monotonic() < until:
            QtCore.QTimer.singleShot(POLL_MS, poll)
        elif answer is None:
            app.withdraw_request(folder, request)
            _finish("saved", "warning", tr("The model is saved as {path}, but Erevnaa.AI did not answer. To open it, "
                                           "go to FoamMesh's tab and choose File > Import.").format(path=where), detail)
        elif answer["ok"]:
            _finish("sent", "info", tr("Sent to FoamMesh: {name}.").format(name=name), detail)
        else:
            _finish("saved", "warning", answer["message"] or
                    tr("The model is saved as {path}, but Erevnaa.AI could not open it. To open it, go to FoamMesh's "
                       "tab and choose File > Import.").format(path=where), detail)

    poll()


def _ask_for_exe(payload, path, warnings, note=""):  # pragma: no cover - requires a GUI session
    """FoamMesh was not found: ask for its .exe. *note* says why the last choice was not taken."""
    _QtCore, QtGui = _qt()
    text = note or tr(model.NOT_FOUND)
    box = _box(ASK_NAME)
    box.setIcon(QtGui.QMessageBox.Question)
    box.setText(text)
    box.setInformativeText(tr("{name} is saved. Choose FoamMesh.exe to open it now; FoamCAD remembers the choice.")
                           .format(name=os.path.basename(path)))
    choose = box.addButton(tr("Choose FoamMesh.exe..."), QtGui.QMessageBox.AcceptRole)
    box.setDefaultButton(choose)
    box.setEscapeButton(box.addButton(QtGui.QMessageBox.Cancel))

    def answered(_result):
        chosen = box.clickedButton() == choose
        box.deleteLater()
        if chosen:
            _pick_exe(payload, path, warnings)
        else:
            _handed_over(payload, path, warnings)

    box.finished.connect(answered)
    LAST[0] = ("ask", text)
    _replace(box)
    box.show()


def _pick_exe(payload, path, warnings):  # pragma: no cover - requires a GUI session
    """The file dialog for FoamMesh.exe; the saved file opens with the choice at once."""
    from foamcad.publish import foammesh_handover as app  # noqa: PLC0415

    try:
        from . import options_host as host  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        import options_host as host  # type: ignore[no-redef]  # noqa: PLC0415
    _QtCore, QtGui = _qt()
    dialog = QtGui.QFileDialog(FoamGui.getMainWindow(), tr("Choose FoamMesh.exe"),
                               os.environ.get("ProgramFiles") or host.default_dialog_folder(),
                               "FoamMesh (%s)" % app.EXE)  # i18n-ok: the program's name
    dialog.setObjectName(PICK_NAME)
    dialog.setFileMode(QtGui.QFileDialog.ExistingFile)
    # BUG-3002, BUG-3348: Qt's own dialog where the preference or the input tools ask for it
    dialog.setOption(QtGui.QFileDialog.DontUseNativeDialog,
                     host.qt_file_dialog_wanted(host._dont_use_native_dialog(), host._input_enabled()))

    def picked(result):
        files = dialog.selectedFiles() if result else []
        dialog.deleteLater()
        if not files:
            _handed_over(payload, path, warnings)
        elif not app.is_foammesh(files[0]):
            _ask_for_exe(payload, path, warnings, tr("{name} is not FoamMesh.exe.").format(
                name=os.path.basename(str(files[0]))))
        else:
            app.remember_exe(str(files[0]))
            _handed_over({**app.launch(path, app.remembered_exe()), "not_found": False}, path, warnings)

    dialog.finished.connect(picked)
    _replace(dialog)
    dialog.open()  # returns at once; show() would never give Windows' own dialog
