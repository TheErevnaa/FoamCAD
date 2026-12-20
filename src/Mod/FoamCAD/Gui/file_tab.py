# SPDX-License-Identifier: LGPL-2.1-or-later
"""The File tab as FoamCAD's first screen (PLAN-032 D and F): its recent-file lists, and File in front while no
model is open. The lists come from ``foamcad.support.project_files``, which the agent tools read too."""

from __future__ import annotations

import os
import time

import FoamApp
import FoamGui

from foamcad.support import project_files
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: command -> the list it shows
LISTS = {"FoamCAD_RecentFiles": "all", "FoamCAD_ProjectFiles": "project", "FoamCAD_Samples": "samples"}
_EMPTY = {"all": "No recent files", "project": "No models in this project yet", "samples": "No samples installed"}
_BUTTONS: list = []  # the ribbon buttons of LISTS


def labels(paths) -> list[str]:
    """The text of each entry: the file name, with its folder when two files share a name."""
    names = [os.path.basename(path) for path in paths]
    return [name if names.count(name) == 1 else f"{name}  ({os.path.basename(os.path.dirname(path))})"
            for name, path in zip(names, paths)]


def open_file(path):  # pragma: no cover - GUI
    if os.path.normcase(os.path.dirname(path)) == os.path.normcase(os.path.join(FoamApp.getResourceDir(), "examples")):
        from . import onboarding  # noqa: PLC0415

        onboarding.open_sample(path)
    else:
        FoamGui.open(path)  # as File > Open: in time slices, and it adds the recent file


def fill(menu, scope):  # pragma: no cover - GUI
    """Read the list now: a menu is filled when it opens, never at start."""
    from PySide import QtCore  # noqa: PLC0415

    menu.clear()
    menu.setToolTipsVisible(True)
    found = project_files.paths(scope, FoamApp)[:project_files.SHOWN]
    for path, label in zip(found, labels(found)):
        action = menu.addAction(label.replace("&", "&&"))
        action.setToolTip(path)
        action.setEnabled(os.path.isfile(path))
        # after the menu has closed: an open runs its own event loop
        action.triggered.connect(lambda _checked=False, p=path: QtCore.QTimer.singleShot(0, lambda: open_file(p)))
    if not found:
        menu.addAction(tr(_EMPTY[scope])).setEnabled(False)


def attach(button, command):  # pragma: no cover - GUI
    """Make a ribbon button open its list with one click."""
    from PySide import QtWidgets  # noqa: PLC0415

    menu = QtWidgets.QMenu(button)
    menu.setObjectName(button.objectName() + "_Menu")
    menu.aboutToShow.connect(lambda: fill(menu, LISTS[command]))
    button.setMenu(menu)
    button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
    button._foamcad_file_list = menu
    _BUTTONS.append(button)
    project_changed()


def project_changed():  # pragma: no cover - GUI
    """Recent in This Project shows only while a project is known."""
    for button in list(_BUTTONS):
        try:
            if button._foamcad_action_name == "FoamCAD_ProjectFiles":
                button.setVisible(bool(project_files.models_folder()))
        except RuntimeError:  # the ribbon page was rebuilt
            _BUTTONS.remove(button)


def anchor(pointer, menus, command, now, recent=1.0):
    """M7 D-B028-10: where the list opens. *menus*: ``(left, top, hidden_at, commands)`` of the ribbon drop-down
    menus. One that holds *command* and closed within *recent* seconds of *now* is the one it was picked from: the
    list takes its place, under its button. Else the list opens at *pointer* (``(x, y)``), as from Find Command."""
    for left, top, hidden_at, commands in menus:
        if command in commands and hidden_at is not None and 0 <= now - hidden_at <= recent:
            return left, top
    return pointer


def popup(command):  # pragma: no cover - GUI
    """The list at the pointer, for Find Command; under the button whose drop-down menu (Quick Start) holds it."""
    from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415

    window = FoamGui.getMainWindow()
    menu = QtWidgets.QMenu(window)
    fill(menu, LISTS[command])
    menu.aboutToHide.connect(menu.deleteLater)
    pointer = QtGui.QCursor.pos()
    menus = [(m.x(), m.y(), getattr(m, "_foamcad_hidden_at", None),
              {getattr(a, "_foamcad_action_name", "") for a in m.actions()})
             for m in window.findChildren(QtWidgets.QMenu) if m.objectName().startswith("FoamCADRibbon_")]
    menu.popup(QtCore.QPoint(*anchor((pointer.x(), pointer.y()), menus, command, time.monotonic())))


def tab_to_show(current, before, shown):
    """D9: the tab to bring forward now that the models in *shown* have a window (*before*: those that had one):
    Design when one was opened from the File tab, File when the last was closed, None to leave the tab alone."""
    if set(shown) - set(before):
        return "Design" if current == "File" else None
    return "File" if before and not shown else None


def place_in_project(doc):  # pragma: no cover - GUI
    """Owner 2026-12-12: a new model of an Erevnaa project saves into its design folder, with no Save As; outside
    a project it stays a temporary model (recovery files only) until Save As names it."""
    path = project_files.design_file(doc.Name)
    if not path or doc.FileName:
        return False
    gui = FoamGui.getDocument(doc.Name)
    untouched = gui is None or not gui.Modified
    doc.FileName = path  # as Document.saveAs does before it writes (save_driver.rename_for_save_as)
    if untouched:  # still untouched: opening a file closes it (Gui::Application::open, open_session)
        name = doc.Name

        def clear():
            # D-B024-3: the file name's change is marked once the event loop runs; a new model is not "changed"
            shown = FoamGui.getDocument(name) if name in FoamApp.listDocuments() else None
            if shown is not None and not doc.UndoCount:
                shown.Modified = False
        clear()
        from PySide import QtCore  # noqa: PLC0415

        QtCore.QTimer.singleShot(0, clear)
    return True


def _place_started(name):  # pragma: no cover - GUI
    doc = FoamApp.listDocuments().get(name)
    if doc is not None and doc.isAutoCreated():  # the Design_00 FoamCAD started with (MainWindow::delayedStartup)
        place_in_project(doc)


class _Follow:  # pragma: no cover - GUI
    """Moves between File and Design as models come and go."""

    def __init__(self, tabs):
        self.tabs, self.before = tabs, set()

    def shown(self):
        names = set()
        for name in FoamApp.listDocuments():
            gui = FoamGui.getDocument(name)
            # a hidden helper document has no 3D view
            if gui is not None and gui.mdiViewsOfType("Gui::View3DInventor"):
                names.add(name)
        return names

    def look(self):
        from . import i18n  # noqa: PLC0415

        try:
            tabs = self.tabs
            if not FoamGui.getMainWindow().isVisible():
                return
            now = self.shown()
            wanted = tab_to_show(i18n.tab_key(tabs, tabs.currentIndex()), self.before, now)
            self.before = now
            for index in range(tabs.count()):
                if wanted and i18n.tab_key(tabs, index) == wanted and tabs.isTabVisible(index):
                    tabs.setCurrentIndex(index)
        except (RuntimeError, AttributeError):  # the window is closing
            pass

    def later(self, *_args):
        from PySide import QtCore  # noqa: PLC0415

        for wait in (0, 300, 1500):  # a file opened in time slices gets its view later than its document
            QtCore.QTimer.singleShot(wait, self.look)

    def slotCreatedDocument(self, document):  # noqa: N802 - FoamCAD API
        from PySide import QtCore  # noqa: PLC0415

        name = document.Name
        QtCore.QTimer.singleShot(0, lambda: _place_started(name))  # marked auto-created after this returns
        self.later()

    def slotDeletedDocument(self, _document):  # noqa: N802
        from PySide import QtCore  # noqa: PLC0415

        QtCore.QTimer.singleShot(300, self.look)  # a reload closes and opens again


_FOLLOW = [None]


def install(tabs):  # pragma: no cover - GUI
    project_files.start()
    if _FOLLOW[0] is None:
        _FOLLOW[0] = _Follow(tabs)
        FoamApp.addDocumentObserver(_FOLLOW[0])
    _FOLLOW[0].tabs = tabs
    from PySide import QtWidgets  # noqa: PLC0415

    area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
    if area is not None and area.background().color().name() == "#a0a0a0":
        # without a theme the core paints the empty area one grey; it is the first thing seen now, so the window's colour
        area.setBackground(area.palette().window())
    _FOLLOW[0].later()  # a file named on the command line is open by now, or soon


__all__ = ["LISTS", "attach", "fill", "install", "labels", "open_file", "place_in_project", "popup", "project_changed",
           "tab_to_show"]
