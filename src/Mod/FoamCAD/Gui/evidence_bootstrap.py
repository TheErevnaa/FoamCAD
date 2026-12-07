# SPDX-License-Identifier: LGPL-2.1-or-later
"""Opt-in live-GUI evidence bootstrap used by release automation only."""

from __future__ import annotations

import os
import runpy
from pathlib import Path

import FoamApp
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

_CALLBACK = [None]


def install_evidence_bootstrap():  # pragma: no cover - live GUI integration
    script_value = os.environ.get("FOAMCAD_GUI_BOOTSTRAP", "")
    if not script_value:
        return None
    script = Path(script_value).resolve()
    if not script.is_file() or script.suffix.lower() != ".py":
        FoamApp.Console.PrintError(
            "[FoamCAD] GUI evidence bootstrap is not a Python file: %s\n" % script
        )
        return None
    from PySide import QtCore, QtWidgets

    attempts = [0]

    def execute():
        try:
            namespace = runpy.run_path(
                str(script), run_name="foamcad_gui_evidence_bootstrap"
            )
            entry = namespace.get("main")
            if not callable(entry):
                raise RuntimeError(tr("GUI evidence script has no main()"))
            entry()
        except Exception as exc:
            FoamApp.Console.PrintError(
                "[FoamCAD] GUI evidence bootstrap failed: %s\n" % exc
            )
            try:
                from PySide import QtWidgets

                QtWidgets.QApplication.closeAllWindows()
                QtWidgets.QApplication.quit()
            except Exception:
                pass

    def wait_for_gui():
        # A clean FoamCAD profile can present migration/first-run dialogs
        # before delayedStartup processes command-line files. Evidence runs
        # have no human to answer them, so record and reject only modal dialogs
        # owned by this isolated test process.
        for widget in QtWidgets.QApplication.topLevelWidgets():
            if isinstance(widget, QtWidgets.QDialog) and widget.isModal():
                FoamApp.Console.PrintWarning(
                    "[FoamCAD] GUI evidence dismissed startup dialog: %s\n"
                    % (widget.windowTitle() or widget.objectName() or type(widget).__name__)
                )
                widget.reject()
        attempts[0] += 1
        try:
            import FoamGui

            probe = FoamApp.newDocument("FoamCADEvidenceReadiness")
            QtWidgets.QApplication.processEvents()
            ready = FoamGui.activeDocument() is not None
            FoamApp.closeDocument(probe.Name)
        except Exception:
            ready = False
        if ready:
            QtCore.QTimer.singleShot(250, execute)
        elif attempts[0] < 40:
            QtCore.QTimer.singleShot(250, wait_for_gui)
        else:
            execute()

    _CALLBACK[0] = wait_for_gui
    QtCore.QTimer.singleShot(250, wait_for_gui)
    return wait_for_gui
