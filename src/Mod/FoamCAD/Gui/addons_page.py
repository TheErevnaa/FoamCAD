# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-034 R3b: Preferences > FoamCAD > Add-ons, FoamCAD's Add-on Manager.

One row per add-on of the user Mod folder (and per ribbon contribution registered from elsewhere): name,
version, publisher, its ribbon tabs, trust, the Enabled tick and why it is not shown. Install, Approve and
Remove act at once; the Enabled ticks are saved with the dialog (the "Disabled extensions" setting, which
``Init.py`` reads before any add-on loads). All the work is `foamcad.addons`; this file is the widgets.

No application or Qt import at module level: `status_text` and `row_texts` run in plain CPython. The
application is asked here, not in `foamcad.addons`, for the user Mod folder and the setting (`mod_dir`,
`params`).
"""

from __future__ import annotations

from foamcad import addons
from foamcad import ribbon as public

try:
    from . import i18n
    from .ribbon_spec import TAB_ORDER
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import i18n  # type: ignore[no-redef]
    from ribbon_spec import TAB_ORDER  # type: ignore[no-redef]


def columns() -> tuple[tuple[str, str], ...]:
    """`(header, hover tip)` of each column, in the interface language."""
    tr = i18n.tr
    return (
        (tr("Enabled"),
         tr("Unticked: the add-on's tab goes at once, and from the next start its GUI code is not loaded")),
        (tr("Add-on"), tr("The add-on's name; hover a row for its id and folder")),
        (tr("Version"), tr("The installed version")),
        (tr("Publisher"), tr("Who published the add-on, as its manifest says")),
        (tr("Ribbon tabs"), tr("The ribbon tabs the add-on adds")),
        (tr("Trust"), tr("Approved: you approved this version with the files it has. Unverified: its tab carries "
                         "\"(unverified)\"")),
        (tr("Status"), tr("Why the add-on is not shown, or what happens at the next start")),
    )


def trust_text(trust: str) -> str:
    return i18n.tr("Approved") if trust == "approved" else i18n.tr("Unverified")


def status_text(state, refusal: str = "") -> str:
    """The Status cell: the first thing the user has to know about this add-on."""
    if state.pending_removal:
        return i18n.tr("Removed at the next start")
    if state.pending_update:
        return i18n.tr("Updated to {version} at the next start").format(version=state.pending_update)
    if state.problems:
        return "; ".join(state.problems)
    if not state.enabled:
        return i18n.tr("Disabled") if not state.loaded else i18n.tr("Disabled; unloaded at the next start")
    if refusal:
        return refusal
    if state.failed:
        return i18n.tr("Failed to load; see the Report view")
    if not state.loaded:
        return i18n.tr("Loads at the next start")
    return ""


def row_texts(state, refusal: str = "") -> tuple[str, ...]:
    """The cells of one row, in `columns()` order (the Enabled cell holds only its tick)."""
    return ("", state.name, state.version, state.publisher, ", ".join(state.tabs),
            trust_text(state.trust), status_text(state, refusal))


def mod_dir() -> str:
    r"""The user Mod folder FoamCAD loads add-ons from (``%APPDATA%\FoamCAD\v1-0\Mod``)."""
    import os

    import FoamApp

    return os.path.join(FoamApp.getUserAppDataDir(), "Mod")


def params():
    """The parameter group of the "Disabled extensions" setting."""
    import FoamApp

    return FoamApp.ParamGet(addons.DISABLED_GROUP)


def hook_refusals() -> dict:
    """`{extension_id: reason}` for the registered contributions the ribbon does not show (label clash, mode
    policy); a disabled add-on is not a refusal here, its tick says it."""
    try:
        from .ribbon_extensions import DISABLED_REASON, admitted_tabs, current_policy
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from ribbon_extensions import DISABLED_REASON, admitted_tabs, current_policy  # type: ignore[no-redef]
    return {extension_id: reason for extension_id, reason in admitted_tabs(current_policy())[1]
            if reason != DISABLED_REASON}


class AddonsPage:
    def __init__(self, parent=None):
        from PySide import QtWidgets

        self.form = QtWidgets.QWidget(parent)
        self.form.setWindowTitle(i18n.tr("Add-ons"))
        layout = QtWidgets.QVBoxLayout(self.form)
        tr = i18n.tr
        note = QtWidgets.QLabel(tr("Installing an add-on runs its code. Changes apply at the next start."), self.form)
        note.setObjectName("FoamCADAddons_Note")
        note.setToolTip(tr(
            "An add-on is Python code that runs inside FoamCAD with your rights; FoamCAD checks the package's "
            "manifest and files, it does not contain the code. Install only add-ons from a publisher you trust. "
            "A new add-on loads, and a disabled one stops loading, when FoamCAD starts again"))
        layout.addWidget(note)
        self.tree = QtWidgets.QTreeWidget(self.form)
        self.tree.setObjectName("FoamCADAddons_List")
        self.tree.setRootIsDecorated(False)
        self.tree.setHeaderLabels([header for header, _hover in columns()])
        for column, (_header, hover) in enumerate(columns()):
            self.tree.headerItem().setToolTip(column, hover)
        self.tree.itemSelectionChanged.connect(self._update_buttons)
        layout.addWidget(self.tree)
        row = QtWidgets.QHBoxLayout()
        self.buttons = {}

        def add(key, text, tip, slot):
            button = QtWidgets.QPushButton(text, self.form)
            button.setObjectName("FoamCADAddons_" + key)
            button.setToolTip(tip)
            button.clicked.connect(slot)
            row.addWidget(button)
            self.buttons[key] = button

        add("Install", tr("Install from file…"),
            tr("Pick an add-on package (.zip), or the foamcad-addon.json of an unpacked add-on. The package is "
               "checked before anything is copied"), self._install_clicked)
        add("Approve", tr("Approve"),
            tr("Mark this version of the add-on as approved by you; \"(unverified)\" leaves its tab"),
            self._approve_clicked)
        add("Remove", tr("Remove"), tr("Delete the add-on's folder, after a confirmation"), self._remove_clicked)
        add("OpenFolder", tr("Open folder"),
            tr("Show the add-on's folder, or the add-ons folder when no row is picked"), self._open_folder)
        row.addStretch(1)
        layout.addLayout(row)
        self.states = []
        self.refresh()

    # -- rows ---------------------------------------------------------------------------------------
    def refresh(self):
        from PySide import QtCore, QtWidgets

        picked = self.selected()
        picked = picked.extension_id if picked is not None else ""
        self.states = addons.list_installed(mod_dir(), params=params(), reserved_labels=TAB_ORDER)
        try:
            refusals = hook_refusals()
        except Exception:  # noqa: BLE001 - the list must still show
            refusals = {}
        self.tree.clear()
        for state in self.states:
            item = QtWidgets.QTreeWidgetItem(list(row_texts(state, refusals.get(state.extension_id, ""))))
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(0, QtCore.Qt.Checked if state.enabled else QtCore.Qt.Unchecked)
            item.setToolTip(1, f"{state.extension_id}\n{state.path}" if state.path else state.extension_id)
            item.setToolTip(6, item.text(6))
            self.tree.addTopLevelItem(item)
            if state.extension_id == picked:
                self.tree.setCurrentItem(item)
        for column in range(self.tree.columnCount()):
            self.tree.resizeColumnToContents(column)
        self._update_buttons()

    def selected(self):
        index = self.tree.indexOfTopLevelItem(self.tree.currentItem()) if self.tree.currentItem() else -1
        return self.states[index] if 0 <= index < len(self.states) else None

    def select(self, name: str) -> bool:
        """Pick the row of the add-on with this id or folder name."""
        for index, state in enumerate(self.states):
            if name.lower() in (state.extension_id, state.folder.lower()):
                self.tree.setCurrentItem(self.tree.topLevelItem(index))
                return True
        return False

    def set_enabled_tick(self, name: str, enabled: bool) -> bool:
        from PySide import QtCore

        if not self.select(name):
            return False
        self.tree.currentItem().setCheckState(0, QtCore.Qt.Checked if enabled else QtCore.Qt.Unchecked)
        return True

    def _update_buttons(self):
        state = self.selected()
        self.buttons["Approve"].setEnabled(bool(state and state.folder and state.trust != "approved"
                                                and not state.problems and state.version))
        self.buttons["Remove"].setEnabled(bool(state and state.folder and not state.pending_removal))

    # -- actions (no dialogs: the live check drives these) ------------------------------------------
    def install_path(self, path: str, replace: bool = False):
        state = addons.install(path, mod_dir(), params=params(), reserved_labels=TAB_ORDER, replace=replace)
        self.refresh()
        self.select(state.extension_id)
        return state

    def approve_selected(self):
        state = self.selected()
        state = addons.approve(state.folder or state.extension_id, mod_dir(), params=params(),
                               reserved_labels=TAB_ORDER)
        self.refresh()
        return state

    def remove_selected(self) -> str:
        state = self.selected()
        outcome = addons.remove(state.folder, mod_dir())
        public.unregister(state.extension_id)  # its tab goes now; its loaded code stays until FoamCAD closes
        if outcome == "removed":
            addons.set_enabled({state.folder, state.extension_id}, True, params())  # a later install starts enabled
        self.refresh()
        return outcome

    # -- buttons ------------------------------------------------------------------------------------
    def _install_clicked(self):  # pragma: no cover - GUI
        import os

        from PySide import QtWidgets

        path, _filter = QtWidgets.QFileDialog.getOpenFileName(
            self.form, i18n.tr("Install an add-on"), "",
            i18n.tr("Add-on package") + f" (*.zip {addons.MANIFEST_NAME})")
        if not path:
            return
        if os.path.basename(path) == addons.MANIFEST_NAME:
            path = os.path.dirname(path)
        box = QtWidgets.QMessageBox
        if box.question(self.form, i18n.tr("Install an add-on"),
                        i18n.tr("Install this add-on? Its code runs inside FoamCAD from the next start.")
                        + "\n\n" + path, box.Yes | box.No, box.Yes) != box.Yes:  # nothing is overwritten here
            return
        try:
            try:
                state = self.install_path(path)
            except addons.AddonError as exc:
                if "already installed" not in str(exc) or box.question(
                        self.form, i18n.tr("Install an add-on"),
                        str(exc) + "\n\n" + i18n.tr("Replace the installed version?"),
                        box.Yes | box.No, box.No) != box.Yes:
                    raise
                state = self.install_path(path, replace=True)
        except addons.AddonError as exc:
            box.warning(self.form, i18n.tr("Add-on not installed"), i18n.kernel_words(exc))
            return
        said = (i18n.tr("Its files are in use. It is updated when FoamCAD starts again.") if state.pending_update
                else i18n.tr("Installed. It loads when FoamCAD starts again."))
        said += f"\n\n{state.name} {state.pending_update or state.version}"
        if state.kept:
            said += "\n\n" + i18n.tr("The earlier folder was kept: {path}").format(path=state.kept)
        box.information(self.form, i18n.tr("Install an add-on"), said)

    def _approve_clicked(self):  # pragma: no cover - GUI
        from PySide import QtWidgets

        try:
            self.approve_selected()
        except addons.AddonError as exc:
            QtWidgets.QMessageBox.warning(self.form, i18n.tr("Add-on not approved"), i18n.kernel_words(exc))

    def _remove_clicked(self):  # pragma: no cover - GUI
        from PySide import QtWidgets

        state = self.selected()
        box = QtWidgets.QMessageBox
        if state is None or box.question(
                self.form, i18n.tr("Remove an add-on"),
                i18n.tr("Remove this add-on and delete its folder? This cannot be undone.")
                + f"\n\n{state.name} {state.version}\n{state.path}", box.Yes | box.No, box.No) != box.Yes:
            return
        try:
            outcome = self.remove_selected()
        except addons.AddonError as exc:
            box.warning(self.form, i18n.tr("Remove an add-on"), i18n.kernel_words(exc))
            return
        if outcome == "scheduled":
            box.information(self.form, i18n.tr("Remove an add-on"),
                            i18n.tr("Its files are in use. It is removed when FoamCAD starts again."))

    def _open_folder(self):  # pragma: no cover - GUI
        import os

        from PySide import QtCore, QtGui

        state = self.selected()
        folder = state.path if state is not None and state.path else mod_dir()
        os.makedirs(folder, exist_ok=True)
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(folder))

    # -- the preference dialog's API ----------------------------------------------------------------
    def loadSettings(self):  # noqa: N802 - FoamCAD API
        self.refresh()

    def saveSettings(self):  # noqa: N802 - FoamCAD API
        from PySide import QtCore

        for index, state in enumerate(self.states):
            enabled = self.tree.topLevelItem(index).checkState(0) == QtCore.Qt.Checked
            if enabled != state.enabled:
                addons.set_enabled({state.folder, state.extension_id}, enabled, params())
        self.refresh()


def install():  # pragma: no cover - GUI
    """Register the page in the FoamCAD group of the preference dialog, after the FoamCAD page."""
    import FoamGui

    FoamGui.addPreferencePage(AddonsPage, "FoamCAD")
