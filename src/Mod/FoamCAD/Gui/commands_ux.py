# SPDX-License-Identifier: LGPL-2.1-or-later
"""Discovery and display commands: find, shortcuts, quick start, isolate.

None of them edits geometry: search and the cheat sheet run other commands,
and isolation goes through CAD.VISIBILITY.SET, so it hides joint markers and
keeps a boolean's consumed operands hidden (BUG-034/045).
"""

from __future__ import annotations

import FoamApp
import FoamGui

try:
    from .icon_map import icon_path
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from icon_map import icon_path  # type: ignore[no-redef]
try:
    from Gui.commands import _FoamCADCommand
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def isolate_hidden(entries) -> list[str]:
    """The objects the newest committed isolate in the journal `entries` hid (BUG-2782); the facade's rule, so
    MCP ``CAD.VISIBILITY.SET isolate=false`` (BUG-3409) and Exit Isolation show the same bodies."""
    from foamcad.facade.dispatch import isolate_hidden as hidden  # noqa: PLC0415

    return hidden(entries)


def isolated_names(doc=None, poll=False) -> list[str]:
    """The objects the document's newest isolate hid that are still hidden: empty when it is not isolated. With
    *poll* (an IsActive), empty while the document's history is still restoring in slices (BUG-4523)."""
    doc = doc or FoamApp.ActiveDocument
    if doc is None:
        return []
    try:
        from .commands import _SESSIONS, session, session_if_ready
    except ImportError:  # pragma: no cover - flat import path
        from commands import _SESSIONS, session, session_if_ready  # type: ignore[no-redef]
    try:
        facade = _SESSIONS.get(doc.Name)
        if facade is None or getattr(facade, "document", None) is not doc:
            # the journal is restored from the document (an isolate saved before a reopen)
            facade = session_if_ready(doc) if poll else session(doc)
            if facade is None:
                return []
        journal = facade.journal
    except Exception:  # noqa: BLE001 - a document closing under a command poll: not isolated
        return []
    cached = getattr(facade, "isolate_cache", None)
    if cached is None or cached[0] is not journal or cached[1] != len(journal):
        # kept on the Facade: it goes when the document closes (BUG-5052)
        cached = facade.isolate_cache = (journal, len(journal), isolate_hidden(journal))
    from foamcad.facade.dispatch import still_isolated  # noqa: PLC0415

    return still_isolated(doc, cached[2], journal)


def is_isolated(doc=None, poll=False) -> bool:
    return bool(isolated_names(doc, poll))


class _UxCommand(_FoamCADCommand):
    menu_text = ""
    tool_tip = ""
    icon_key = "whatsthis"

    def GetResources(self):  # noqa: N802 - FoamCAD API
        # The base appends the row's disclosure when it is uncertified (BUG-194).
        resources = super().GetResources()
        resources["Pixmap"] = icon_path(self.icon_key)
        return resources

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return True


class CommandSearch(_UxCommand):
    menu_text = "Find Command…"
    tool_tip = "Search every tool by name or synonym (extrude, fillet, boolean, export stl…)"
    icon_key = "inspectdock"

    def Activated(self):  # noqa: N802 - FoamCAD API
        from . import command_search
        command_search.show_dialog()


class KeyboardShortcuts(_UxCommand):
    menu_text = "Keyboard Shortcuts…"
    tool_tip = "List the keyboard shortcuts and change them in Customize"
    icon_key = "customize"

    def Activated(self):  # noqa: N802 - FoamCAD API
        from . import shortcuts
        shortcuts.show_dialog()


class QuickStart(_UxCommand):
    menu_text = "Quick Start"
    tool_tip = "A short guided tour of the main tools, with sample models to try them on"
    icon_key = "whatsthis"

    def Activated(self):  # noqa: N802 - FoamCAD API
        from . import onboarding
        onboarding.show_tour()


class WhatsNew(_UxCommand):
    menu_text = "What's New"
    tool_tip = "What changed in this version of FoamCAD"
    icon_key = "whatsthis"

    def Activated(self):  # noqa: N802 - FoamCAD API
        from . import onboarding
        onboarding.show_whats_new()


class _FileList(_UxCommand):
    """PLAN-032 F1: the list at the pointer; the ribbon's own buttons open it in place."""

    command = ""

    def Activated(self):  # noqa: N802 - FoamCAD API
        from . import file_tab
        file_tab.popup(self.command)


class RecentFiles(_FileList):
    command = "FoamCAD_RecentFiles"
    menu_text = "Recent Files"
    tool_tip = "Open one of the files used last, from any folder"
    icon_key = "recentfiles"


class ProjectFiles(_FileList):
    command = "FoamCAD_ProjectFiles"
    menu_text = "Recent in This Project"
    tool_tip = "Open one of the models in this project's design folder, last changed first"
    icon_key = "projectfiles"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        from foamcad.support.project_files import models_folder
        return bool(models_folder())


class Samples(_FileList):
    command = "FoamCAD_Samples"
    menu_text = "Samples"
    tool_tip = "Open one of FoamCAD's example models"
    icon_key = "open"


def _visibility(**params):
    try:
        from .commands import invoke
    except ImportError:  # pragma: no cover - flat import path
        from commands import invoke  # type: ignore[no-redef]
    return invoke("CAD.VISIBILITY.SET", **params)


class IsolateSelection(_UxCommand):
    """CAD.VISIBILITY.SET isolate: joint markers hide too, operands stay hidden."""

    menu_text = "Isolate"
    tool_tip = ("Hide everything except the selection; with nothing selected while isolated, show everything "
                "again (as Exit Isolation does)")
    icon_key = "isolatesel"  # BUG-4725: the ribbon button's key; "isolate" is Display's Isolate Domain
    operation_id = "CAD.VISIBILITY.SET"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        # ISSUE-25: no 2,000-object list per ribbon poll. BUG-2782: also on while isolated, so the ribbon button
        # that carries Exit Isolation in its menu is not disabled with nothing selected (after an MCP isolate).
        return FoamGui.Selection.hasSelection("", 1) or is_isolated(poll=True)

    def Activated(self):  # noqa: N802 - FoamCAD API
        doc = FoamApp.ActiveDocument
        selected = [o for o in FoamGui.Selection.getSelection() if o.Document is doc]
        if doc is None:
            return
        if not selected:  # the toggle: Isolate with nothing picked while isolated exits it
            ExitIsolation().Activated()
            return
        if is_isolated(doc):
            ExitIsolation().Activated()
        _visibility(objects=[o.Name for o in dict.fromkeys(selected)], visible=True, isolate=True)


class ExitIsolation(_UxCommand):
    menu_text = "Exit Isolation"
    tool_tip = "Show again what Isolate hid"
    icon_key = "showall"
    operation_id = "CAD.VISIBILITY.SET"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return is_isolated(poll=True)

    def Activated(self):  # noqa: N802 - FoamCAD API
        names = isolated_names()  # BUG-2782: whichever route isolated (this command, MCP, a script)
        if names:
            _visibility(objects=names, visible=True)


COMMANDS = {
    "FoamCAD_CommandSearch": CommandSearch,
    "FoamCAD_KeyboardShortcuts": KeyboardShortcuts,
    "FoamCAD_QuickStart": QuickStart,
    "FoamCAD_WhatsNew": WhatsNew,
    "FoamCAD_RecentFiles": RecentFiles,
    "FoamCAD_ProjectFiles": ProjectFiles,
    "FoamCAD_Samples": Samples,
    "FoamCAD_IsolateSelection": IsolateSelection,
    "FoamCAD_ExitIsolation": ExitIsolation,
}


def offer_split_for_multi_solid(obj) -> bool:
    """D-10: Pull needs one solid; say so up front and offer the split.

    Returns True when *obj* holds several solids (the caller stops). The split
    is DIRECT.SPLIT.BODY without a tool, run only if the user asks for it.
    """
    shape = getattr(obj, "Shape", None)
    solids = len(shape.Solids) if shape is not None else 0
    if solids <= 1:
        return False
    from PySide import QtWidgets
    box = QtWidgets.QMessageBox(FoamGui.getMainWindow())
    box.setIcon(QtWidgets.QMessageBox.Information)
    box.setWindowTitle(tr("Pull"))
    box.setText(tr("{Label} holds {solids} separate solids. Pull works on one solid at a time.").format(
                    Label=obj.Label, solids=solids))
    box.setInformativeText(tr("Split it into one body per solid, then pick the face again."))
    split = box.addButton(tr("Split into bodies"), QtWidgets.QMessageBox.AcceptRole)
    box.setDefaultButton(box.addButton(QtWidgets.QMessageBox.Cancel))  # BUG-3954: Return must not split the body
    from .options_host import document_left  # noqa: PLC0415

    before = FoamApp.ActiveDocument  # BUG-5047
    run = getattr(box, "exec", None) or box.exec_
    run()
    if box.clickedButton() is split and not document_left(before):
        try:
            from .commands import invoke
            from .family_async import call
        except ImportError:
            from commands import invoke
            from family_async import call

        def split_done(result):
            if result is None or not getattr(result, "succeeded", False):
                FoamApp.Console.PrintWarning(
                    "[FoamCAD] Split: %s\n" % getattr(result, "message", "did not complete")
                )

        call(invoke, "DIRECT.SPLIT.BODY", split_done, base=obj.Name)
    return True
