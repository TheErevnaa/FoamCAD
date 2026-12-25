# SPDX-License-Identifier: LGPL-2.1-or-later
"""D8 (UX-10): Help > Support Bundle -- a local, redacted diagnostics zip.

Writes fault.log, the Report view text and a version line into a zip the user
picks the place for, and lists (never copies) crash dumps. Nothing is uploaded:
the user decides whether and where the file goes.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import FoamApp
import FoamGui

try:
    from .statusbar import user_error, user_message
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error, user_message  # type: ignore[no-redef]
try:
    from Gui.commands import _FoamCADCommand
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr, trn
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr, trn  # type: ignore[no-redef]


def report_view_text() -> str:  # pragma: no cover - GUI
    from PySide import QtWidgets

    window = FoamGui.getMainWindow()
    view = window.findChild(QtWidgets.QTextEdit, "Report view") if window is not None else None
    return view.toPlainText() if view is not None else ""


#: BUG-203: Report view lines kept (oldest dropped first); preference ReportViewMaxLines, 0 = no cap.
REPORT_VIEW_MAX_LINES = 20000


def install_report_cap() -> int:  # pragma: no cover - GUI
    """Cap the Report view's line count so a long session's log stops growing without bound."""
    from PySide import QtWidgets

    window = FoamGui.getMainWindow()
    view = window.findChild(QtWidgets.QTextEdit, "Report view") if window is not None else None
    if view is None:
        raise RuntimeError(tr("no Report view yet"))
    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    limit = max(0, params.GetInt("ReportViewMaxLines", REPORT_VIEW_MAX_LINES))
    view.document().setMaximumBlockCount(limit)
    return limit


def _choose_output(default):  # pragma: no cover - replaced by GUI checks
    try:
        from .options_host import file_dialog
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import file_dialog  # type: ignore[no-redef]

    return file_dialog("save", FoamGui.getMainWindow(), tr("Save support bundle"), "Zip file (*.zip)",
                       key="support", name=default, any_document=True)


def support_start_folder(remembered, general, documents, isdir=None) -> str:
    """BUG-3324: where the save dialog opens: the folder it was last left in, else the general file-dialog
    folder (Preferences > General FileOpenSavePath), else Documents. Pure; `isdir` defaults to os.path.isdir."""
    import os

    isdir = isdir or os.path.isdir
    for folder in (remembered, general):
        if folder and isdir(str(folder)):
            return str(folder)
    return str(documents)


def _support_output_default(filename):  # pragma: no cover - preference store
    try:
        from .options_host import dialog_folder
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import dialog_folder  # type: ignore[no-redef]

    general = FoamApp.ParamGet("User parameter:BaseApp/Preferences/General").GetString("FileOpenSavePath", "")
    folder = support_start_folder(dialog_folder("support"), general, Path.home() / "Documents")
    return str(Path(folder) / filename)


def _user_names():
    """Account and home-folder names, so a bare user name (not only a path) is removed from the text."""
    import getpass

    names = []
    for name in (getpass.getuser(), Path.home().name):
        if name and name not in names:
            names.append(name)
    return names


def version_text(version=None):
    """The build version as "1.0.0" (BUG-3004: it was joined with "/" and read "1/0/0")."""
    return ".".join(str(part) for part in (FoamApp.Version() if version is None else version)[:3])


def _bundle_ids(stamp):
    """Identifiers that tie a bundle to a build and a session. No file names, no geometry."""
    import hashlib

    ids = {"bundle": "FCSB-" + stamp, "foamcad_version": version_text()}
    try:
        ids["build_revision"] = str(FoamApp.Version()[3])
    except IndexError:  # pragma: no cover - older Version() shapes
        pass
    document = FoamApp.ActiveDocument
    if document is not None:  # a hash, not the name: the name can say what the project is
        ids["active_document_id"] = hashlib.sha256(document.Name.encode("utf-8")).hexdigest()[:12]
        ids["objects_in_document"] = len(document.Objects)
    return ids


def _confirm_preview(text):  # pragma: no cover - replaced by GUI checks
    from PySide import QtWidgets

    box = QtWidgets.QMessageBox(FoamGui.getMainWindow())
    box.setObjectName("FoamCADSupportBundlePreview")
    box.setWindowTitle(tr("Support Bundle - review before saving"))
    box.setIcon(QtWidgets.QMessageBox.Information)
    box.setText(text)
    save = box.addButton(tr("Choose where to save..."), QtWidgets.QMessageBox.AcceptRole)
    box.addButton(QtWidgets.QMessageBox.Cancel)
    box.exec()
    return box.clickedButton() is save


class SupportBundle(_FoamCADCommand):
    menu_text = "Support Bundle"
    tool_tip = ("Save fault.log, the Report view and version details to a zip you can send to support. "
                "Passwords, tokens, e-mail addresses and your user name are removed; crash dumps are listed, "
                "not included. Nothing is sent anywhere.")
    icon_key = "supportbundle"
    operation_id = ""

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return True

    def Activated(self, output=None, confirm=None):  # noqa: N802 - FoamCAD API
        """Build the bundle, SHOW what it holds, and only then write it where the user chooses.

        `output` given (a script or a check) skips the dialogs; `confirm(text) -> bool` replaces the
        preview dialog (checks drive it without a modal).
        """
        import shutil
        from datetime import datetime

        from foamcad.release import support_bundle

        diagnostics = Path(FoamApp.getUserAppDataDir()) / "Diagnostics"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        system = "FoamCAD %s; Python %s; %s" % (version_text(), sys.version.split()[0], sys.platform)
        try:
            with tempfile.TemporaryDirectory() as stage:
                inputs, info = support_bundle.stage_local_inputs(
                    diagnostics, report_view_text(), system, Path(stage), ids=_bundle_ids(stamp),
                    user_names=_user_names())
                built = Path(stage) / "built" / "support.zip"
                manifest = support_bundle.assemble(Path(stage), built, inputs, candidate_id="local",
                                                   support_case_id="FCSB-" + stamp)
                if output is None:
                    ask = confirm or _confirm_preview
                    if not ask(support_bundle.preview_text(manifest, info)):
                        user_message(tr("[FoamCAD] support bundle cancelled: nothing was saved\n"), whole=True)
                        return None
                    output = _choose_output(_support_output_default(f"FoamCAD-support-{stamp}.zip"))
                    if not output:
                        user_message(tr("[FoamCAD] support bundle cancelled: nothing was saved\n"), whole=True)
                        return None
                Path(output).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(built, output)
        except (OSError, support_bundle.SupportBundleError) as exc:
            user_error(tr("[FoamCAD] Support Bundle could not be made: %s. Nothing was saved; check the folder is "
                       "writable and try again.\n") % exc)
            return None
        user_message(tr("[FoamCAD] support bundle saved: {path} ({files} files, {dumps} listed, none copied)\n")
                     .format(path=output, files=len(manifest["entries"]) + 1,  # and support-manifest.json (D-B028-5)
                             dumps=trn("%d crash dump", "%d crash dumps", info["dumps"]) % info["dumps"]),
                     whole=True)  # M7 D-B028-8: the file name was cut off at 1280 px
        return manifest


class DocumentRecovery(_FoamCADCommand):
    """BUG-4653: start-up no longer opens Document Recovery; the checkpoints it keeps are reviewed from here."""
    menu_text = "Document Recovery"
    tool_tip = ("Review checkpoints and documents kept from an earlier session that ended unexpectedly. "
                "Restoring makes a new file; originals and checkpoints are kept.")
    icon_key = "docrecovery"
    operation_id = ""

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return True

    def Activated(self):  # noqa: N802 - FoamCAD API
        from .recovery_dialog import _review_requested
        _review_requested()


COMMANDS = {"FoamCAD_SupportBundle": SupportBundle, "FoamCAD_DocumentRecovery": DocumentRecovery}
