# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Master Layout panel (CR-07 / Q06): published interfaces, consumed links, where-used and repair.

Same rule as every other panel here: it renders and routes, it never decides. The tables are
``foamcad.cad.layout.where_used_report`` (read-only); every button that changes anything ends in
``commands.invoke`` on a ``CAD.LAYOUT.*`` operation, so each press is one undo step and a refusal
(a cycle, a kind mismatch, a missing file) is shown in the panel's status line with the facade's own words.

Top table: the links this document holds, with the live state of each (current / stale / frozen /
missing / cycle) and its update mode as an editable combo. Bottom table: what this document publishes and
who uses it. Update, Update Selected (with the "include frozen" option), Consume..., and Repair
(locate, re-point, break) act on the selected link. Dialogs take Enter for OK and Esc for Cancel.

The pure helpers (``state_label``, ``used_by_text``, ``candidate_text``) take plain values for the unit tests.
"""

from __future__ import annotations

import os

import FoamApp
import FoamGui

try:  # pragma: no cover - depends on which import path FoamCAD used
    from .commands import invoke
    from .family_async import call
    from .panel import _dock, _find_dock
except ImportError:  # pragma: no cover
    from commands import invoke
    from family_async import call
    from panel import _dock, _find_dock

from foamcad.cad import layout_model as M  # noqa: E402
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
    from . import tool_guidance
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]
    import tool_guidance  # type: ignore[no-redef]

_DOCK_NAME = "FoamCADLayoutPanel"
_LINK_COLUMNS = ("Link", "Interface", "Kind", "Source", "Mode", "State", "Note")
_PUBLISHED_COLUMNS = ("Interface", "Kind", "Source", "Version", "Used by")
#: D-B061-1: the columns that answer the tool come first on screen (the model's column order is unchanged); in the
#: narrow dock Mode, State and Used by lay beyond the right edge.
_LINK_SHOWN = ("Link", "Mode", "State", "Interface", "Kind", "Source", "Note")
_PUBLISHED_SHOWN = ("Interface", "Used by", "Version", "Kind", "Source")


def shown_order(columns, shown):
    """The logical column index for each visual position."""
    return [columns.index(name) for name in shown]


def _show_first(table, columns, shown):  # pragma: no cover - requires a GUI session
    header = table.horizontalHeader()
    for visual, logical in enumerate(shown_order(columns, shown)):
        header.moveSection(header.visualIndex(logical), visual)

#: Longest note shown in a cell; the tooltip carries all of it.
_CELL_NOTE = 90

#: BUG-2459: update modes in words; the codes (``layout_model.MODES``) are values sent to the facade.
_MODE_TEXT = {"automatic": "automatic", "manual": "manual", "frozen": "frozen"}
_STATE_TEXT = {
    "current": "Current",
    "stale": "Stale - source changed",
    "frozen": "Frozen",
    "missing": "Missing - last geometry kept",
    "cycle": "Cycle - last geometry kept",
}


# ------------------------------------------------------------------ pure helpers


def _file_dialog(*args, **kwargs):  # pragma: no cover - GUI
    """`options_host.file_dialog`: opens where this kind of file was last chosen (2C.5)."""
    try:
        from .options_host import file_dialog  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import file_dialog  # type: ignore[no-redef]  # noqa: PLC0415
    return file_dialog(*args, **kwargs)


def state_label(state: str) -> str:
    return tr(_STATE_TEXT.get(state, state))


def used_by_text(used_by) -> str:
    if not used_by:
        return tr("not used")
    parts = []
    for row in used_by:
        if row.get("up_to_date", True):
            parts.append("%s:%s" % (os.path.basename(row["document"]), row["local"]))
        else:
            parts.append(tr("%s:%s (out of date)") % (os.path.basename(row["document"]), row["local"]))
    return "%d - %s" % (len(parts), ", ".join(parts))


def candidate_text(candidate) -> str:
    how = tr("same document") if candidate.get("uid_match") else tr("same file name")
    return "%s  [%s]" % (candidate["path"], how)


def chosen_source(box) -> str:
    """The Master file: a listed candidate's path (BUG-4758: its row also says how it matched), else the typed text."""
    text = box.currentText()
    index = box.findText(text)
    return str(box.itemData(index)) if index >= 0 else text


def search_folders(text: str) -> list[str]:
    """The folders typed into a Search field: separated by ``;`` or new lines, blanks dropped, each once."""
    out: list[str] = []
    for part in str(text or "").replace("\n", ";").split(";"):
        folder = part.strip().strip('"')
        if folder and folder not in out:
            out.append(folder)
    return out


def search_problem(folders, isdir=os.path.exists) -> str:
    """Why the search folders cannot be scanned (empty: they can). PLAN-024 W3-H (BUG-2981 / audit proposed 011):
    a folder that does not exist is refused with its name instead of being scanned as nothing."""
    missing = [f for f in folders if not isdir(f)]
    if missing:
        return tr("no such folder or file: %s") % "; ".join(missing)  # D-B061-5: the operation's own words
    return ""


#: CAD.LAYOUT.REPAIR actions in the order the Repair form offers them (codes sent; `layout_model.REPAIR_ACTIONS`).
REPAIR_ORDER = ("locate", "repoint", "break")  # i18n-ok: values sent


def repair_request(name: str, action: str, source: str = "", interface: str = "", search=()) -> dict:
    """CAD.LAYOUT.REPAIR params from the Repair form; raises ValueError with the reason a field is refused."""
    name = str(name or "").strip()
    if not name:
        raise ValueError(tr("select the link to repair"))
    if action not in REPAIR_ORDER:
        raise ValueError(tr("choose locate, re-point or break"))
    params = {"name": name, "action": action}
    if action == "repoint":
        if not str(source or "").strip():
            raise ValueError(tr("re-point needs the master file"))
        params["source"] = str(source).strip()
        if str(interface or "").strip():
            params["interface"] = str(interface).strip()
    if action == "locate" and list(search):
        params["search"] = list(search)
    return params


def default_kind(type_id: str) -> str:
    """The interface kind a selected object most likely stands for."""
    if type_id in ("Part::DatumPoint", "PartDesign::Point"):
        return "datum_point"
    if type_id in ("Part::DatumPlane", "PartDesign::Plane", "Part::Plane", "App::Plane"):
        return "datum_plane"
    if type_id == "Spreadsheet::Sheet":
        return "parameter"
    return "curve_set"


def outcome_text(result) -> str:
    if result is None:
        return tr("no result")
    text = str(getattr(result, "message", "") or "").strip()
    status = getattr(getattr(result, "status", None), "value", None) or str(getattr(result, "status", ""))
    warnings = [str(w) for w in (getattr(result, "warnings", None) or ())]
    head = text or status
    return head + ("  |  " + "  |  ".join(warnings) if warnings else "")


def status_text(counts: str, result: str = "") -> str:
    """BUG-4607: the dock's status line: the last action's result (a refusal's cycle chain, Break's independence
    note) stays above the link counts when the tables are read again, until the next panel action."""
    return "%s\n%s" % (result, counts) if result else counts


# ------------------------------------------------------------------ Qt plumbing


def _qt():
    from PySide import QtCore, QtGui  # noqa: PLC0415 - FoamCAD's Qt shim
    return QtCore, QtGui


def _window():
    return FoamGui.getMainWindow()


def _payload(result, kind):
    for artifact in getattr(result, "artifacts", None) or ():
        if artifact.kind == kind:
            return artifact.payload
    return None


def _status(text):  # pragma: no cover - requires a GUI session
    dock = _find_dock(_DOCK_NAME)
    if dock is not None:
        dock._foamcad_result = text  # BUG-4607: a later refresh keeps it above the counts
        dock._foamcad_status.setText(text)
    FoamApp.Console.PrintMessage("[FoamCAD] %s\n" % (text,))


def _dialog(title):  # pragma: no cover - requires a GUI session
    _, QtGui = _qt()
    dialog = QtGui.QDialog(_window())
    dialog.setWindowTitle(title)
    layout = QtGui.QVBoxLayout(dialog)
    form = QtGui.QFormLayout()
    layout.addLayout(form)
    return dialog, layout, form


def _ok_cancel(dialog, layout, ok_text="OK"):  # pragma: no cover - requires a GUI session
    _, QtGui = _qt()
    box = QtGui.QDialogButtonBox(QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel, dialog)
    box.button(QtGui.QDialogButtonBox.Ok).setText(ok_text)
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    layout.addWidget(box)
    return box


def _open_form(dialog, apply, status=None):  # pragma: no cover - requires a GUI session
    """Show a Publish / Where Used / Repair form beside the panel, non-modal (PLAN-024 W3-H, D9).

    ``apply()`` returns None when it sent the operation (the form closes), False when it sent it and the form
    stays open for the answer, else the reason it refused, which is shown in the
    form's status line; Done waits for a changed value. Through ``assembly_card_host.adopt``: Enter / Done
    commit once, a click on empty canvas commits at the form's values, one Esc closes it with no undo step."""
    QtCore, QtGui = _qt()
    if status is None:
        status = QtGui.QLabel("", dialog)
        status.setWordWrap(True)
        status.setObjectName(dialog.objectName() + "_status")
        dialog.layout().addWidget(status)
    box = dialog.findChild(QtGui.QDialogButtonBox)
    ok_button = box.button(QtGui.QDialogButtonBox.Ok) if box is not None else None

    def run():
        try:
            refusal = apply()
        except ValueError as exc:
            refusal = kernel_words(exc)
        if refusal is False:  # sent; the form stays open for the answer (Locate's candidates)
            return
        if refusal:
            setter = getattr(dialog, "_foamcad_set_invalid", None)
            if setter is not None:
                setter(refusal)
            else:
                status.setText(refusal)
        else:
            dialog.accept()

    def ok(*_):
        commit = getattr(dialog, "_foamcad_commit", None)
        return commit(run) if commit is not None else run()

    if box is not None:
        box.accepted.disconnect()
        box.accepted.connect(ok)
    try:
        try:
            from . import assembly_card_host  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            import assembly_card_host  # type: ignore[no-redef]  # noqa: PLC0415
        assembly_card_host.adopt(dialog, status, ok_button)
    except Exception as exc:  # noqa: BLE001 - the form still works with Enter, Done and Esc
        FoamApp.Console.PrintWarning("[FoamCAD] Layout form: D9 surface not attached: %s\n" % (exc,))
    dialog.setModal(False)
    dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
    dialog._foamcad_status_label = status
    dialog.show()
    dialog.raise_()
    return dialog


def _report(result, what):  # pragma: no cover - requires a GUI session
    text = "%s: %s" % (what, outcome_text(result))
    dock = _find_dock(_DOCK_NAME)
    if dock is not None:  # BUG-4607: kept by every later refresh (the document follower's too)
        dock._foamcad_result = text
    if refresh() is None:
        _status(text)
    else:
        FoamApp.Console.PrintMessage("[FoamCAD] %s\n" % (text,))
    return result


def _layout_call(operation_id, what, **params):  # pragma: no cover - requires a GUI session
    """A CAD.LAYOUT.* command, reported in the panel when it has finished."""
    return call(invoke, operation_id, lambda result: _report(result, what), **params)


def _selected_link():  # pragma: no cover - requires a GUI session
    dock = _find_dock(_DOCK_NAME)
    if dock is None:
        return ""
    table = dock._foamcad_links
    row = table.currentRow()
    item = table.item(row, 0) if row >= 0 else None
    return item.text() if item is not None else ""


def _selected_interface():  # pragma: no cover - requires a GUI session
    dock = _find_dock(_DOCK_NAME)
    if dock is None:
        return ""
    table = dock._foamcad_published
    row = table.currentRow()
    item = table.item(row, 0) if row >= 0 else None
    return item.text() if item is not None else ""


# ------------------------------------------------------------------ the dock


def show_layout_panel():  # pragma: no cover - requires a GUI session
    """Open (or focus) the Master Layout dock."""
    QtCore, QtGui = _qt()
    dock, body, is_new = _dock(_DOCK_NAME, tr("FoamCAD Master Layout"))
    if is_new:
        layout = QtGui.QVBoxLayout(body)
        intro = QtGui.QLabel(body)
        tool_guidance.set_note(
            intro, tr("Geometry taken from master documents, and the geometry this document publishes."),
            tr("Parts take named geometry from a saved master document. A consumed copy keeps its last "
            "good geometry if the master moves, loses the interface or would form a cycle; automatic "
            "links follow the master when you press Update, manual links only when selected, frozen "
            "links never unless forced."))
        intro.setWordWrap(True)
        layout.addWidget(intro)

        heading = QtGui.QLabel(tr("Consumed from master documents"), body)
        layout.addWidget(heading)
        links = QtGui.QTableWidget(0, len(_LINK_COLUMNS), body)
        links.setObjectName("FoamCADLayoutLinks")
        links.setHorizontalHeaderLabels([tr(c) for c in _LINK_COLUMNS])
        links.setSelectionBehavior(QtGui.QAbstractItemView.SelectRows)
        links.setSelectionMode(QtGui.QAbstractItemView.SingleSelection)
        links.setEditTriggers(QtGui.QAbstractItemView.NoEditTriggers)
        links.verticalHeader().setVisible(False)
        links.horizontalHeader().setStretchLastSection(True)
        _show_first(links, _LINK_COLUMNS, _LINK_SHOWN)
        layout.addWidget(links)

        row1 = QtGui.QHBoxLayout()
        buttons = {}
        for key, label, tip in (
                ("consume", "Consume...", "Take a published interface from a saved master document (CAD.LAYOUT.CONSUME)"),
                ("update_all", "Update", "Re-read every master; automatic links follow it, manual and frozen ones are left as they are (CAD.LAYOUT.UPDATE)"),
                ("update_selected", "Update Selected", "Update the selected link now, whatever its mode except frozen (CAD.LAYOUT.UPDATE)")):
            button = QtGui.QPushButton(tr(label), body)
            button.setObjectName("FoamCADLayout_" + key)
            button.setToolTip(tr(tip))
            row1.addWidget(button)
            buttons[key] = button
        force = QtGui.QCheckBox(tr("Include frozen"), body)
        force.setObjectName("FoamCADLayout_force")
        force.setToolTip(tr("Let Update Selected also refresh a frozen link (force)"))
        row1.addWidget(force)
        row1.addStretch(1)
        layout.addLayout(row1)

        row2 = QtGui.QHBoxLayout()
        repair_label = QtGui.QLabel(tr("Repair selected link:"), body)
        row2.addWidget(repair_label)
        for key, label, tip in (
                ("locate", "Locate...", "Search for the moved or renamed master by its document id (CAD.LAYOUT.REPAIR locate)"),
                ("repoint", "Re-point...", "Follow another master file or interface (CAD.LAYOUT.REPAIR repoint)"),
                ("break", "Break Link", "Keep the geometry as independent copy and forget the master (CAD.LAYOUT.REPAIR break)")):
            button = QtGui.QPushButton(tr(label), body)
            button.setObjectName("FoamCADLayout_" + key)
            button.setToolTip(tr(tip))
            row2.addWidget(button)
            buttons[key] = button
        row2.addStretch(1)
        layout.addLayout(row2)

        layout.addWidget(QtGui.QLabel(tr("Published by this document"), body))
        published = QtGui.QTableWidget(0, len(_PUBLISHED_COLUMNS), body)
        published.setObjectName("FoamCADLayoutPublished")
        published.setHorizontalHeaderLabels([tr(c) for c in _PUBLISHED_COLUMNS])
        published.setSelectionBehavior(QtGui.QAbstractItemView.SelectRows)
        published.setSelectionMode(QtGui.QAbstractItemView.SingleSelection)
        published.setEditTriggers(QtGui.QAbstractItemView.NoEditTriggers)
        published.verticalHeader().setVisible(False)
        published.horizontalHeader().setStretchLastSection(True)
        _show_first(published, _PUBLISHED_COLUMNS, _PUBLISHED_SHOWN)
        layout.addWidget(published)

        row3 = QtGui.QHBoxLayout()
        for key, label, tip in (
                ("publish", "Publish...", "Publish the selected datum, sketch or parameter under a name (CAD.LAYOUT.PUBLISH)"),
                ("unpublish", "Unpublish", "Withdraw the selected interface; consumers keep their geometry and are flagged missing (CAD.LAYOUT.UNPUBLISH)"),
                ("refresh", "Refresh", "Re-read states and scan this document's folder for consumers")):
            button = QtGui.QPushButton(tr(label), body)
            button.setObjectName("FoamCADLayout_" + key)
            button.setToolTip(tr(tip))
            row3.addWidget(button)
            buttons[key] = button
        row3.addStretch(1)
        layout.addLayout(row3)

        status = QtGui.QLabel("", body)
        status.setObjectName("FoamCADLayoutStatus")
        status.setWordWrap(True)
        layout.addWidget(status)

        dock._foamcad_links = links
        dock._foamcad_published = published
        dock._foamcad_status = status
        dock._foamcad_force = force
        dock._foamcad_buttons = buttons
        buttons["consume"].clicked.connect(lambda *_: consume())
        buttons["update_all"].clicked.connect(lambda *_: update())
        buttons["update_selected"].clicked.connect(lambda *_: update(names=[_selected_link()] if _selected_link() else None,
                                                                    force=force.isChecked()))
        buttons["locate"].clicked.connect(lambda *_: repair(action="locate"))
        buttons["repoint"].clicked.connect(lambda *_: repair(action="repoint"))
        buttons["break"].clicked.connect(lambda *_: repair(action="break"))
        buttons["publish"].clicked.connect(lambda *_: publish())
        buttons["unpublish"].clicked.connect(lambda *_: unpublish())
        buttons["refresh"].clicked.connect(lambda *_: show_layout_panel())
        _follow_document(dock, QtCore)
    dock._foamcad_result = ""  # BUG-4607: a new panel action; the last one's result goes
    refresh()
    return dock


#: The App document observer that keeps the dock in step with Undo/Redo (BUG-2976); one at a time.
_DOC_FOLLOWER = [None]


class _LayoutFollower:
    """Re-read the tables after Undo/Redo or a document switch (BUG-2976): the tables were refreshed only after the
    panel's own actions, so undoing an Unpublish left the withdrawn interface off the Published list."""

    def __init__(self, timer):
        self.timer = timer

    def _poke(self, *_args):
        try:
            self.timer.start()
        except RuntimeError:  # the dock (and its timer) is gone: stop listening
            unfollow_document()

    slotUndoDocument = _poke  # noqa: N815 - FoamCAD API
    slotRedoDocument = _poke  # noqa: N815 - FoamCAD API
    slotActivateDocument = _poke  # noqa: N815 - FoamCAD API


def unfollow_document():
    """Remove the dock's document observer (the dock closed)."""
    follower, _DOC_FOLLOWER[0] = _DOC_FOLLOWER[0], None
    if follower is not None:
        try:
            FoamApp.removeDocumentObserver(follower)
        except Exception:  # noqa: BLE001 - already removed
            pass


def _follow_document(dock, QtCore):  # pragma: no cover - requires a GUI session
    """A debounced refresh of ``dock`` on the document's Undo/Redo; the observer goes with the dock."""
    timer = QtCore.QTimer(dock)
    timer.setSingleShot(True)
    timer.setInterval(0)
    timer.timeout.connect(lambda: refresh())
    unfollow_document()
    _DOC_FOLLOWER[0] = _LayoutFollower(timer)
    FoamApp.addDocumentObserver(_DOC_FOLLOWER[0])
    dock.destroyed.connect(lambda *_: unfollow_document())
    dock._foamcad_doc_timer = timer
    return timer


def refresh(report=None):  # pragma: no cover - requires a GUI session
    """Re-read both tables from the document (read-only), or render ``report`` (CAD.LAYOUT.WHERE_USED's)."""
    dock = _find_dock(_DOCK_NAME)
    if dock is None:
        return None
    QtCore, QtGui = _qt()
    doc = FoamApp.ActiveDocument
    links, published = dock._foamcad_links, dock._foamcad_published
    keep_link, keep_interface = _selected_link(), _selected_interface()
    links.setRowCount(0)
    published.setRowCount(0)
    if doc is None:
        dock._foamcad_status.setText(tr("No active document."))
        return None
    if report is None:
        from foamcad.cad import layout  # noqa: PLC0415
        try:
            report = layout.where_used_report(doc, getattr(dock, "_foamcad_search", None) or None)
        except Exception as exc:  # noqa: BLE001 - a broken source must not break the panel
            dock._foamcad_status.setText(tr("Could not read the layout: %s") % kernel_words(exc))
            return None
    for row in report["consumes"]:
        i = links.rowCount()
        links.insertRow(i)
        cells = (row["link"], row["interface"], row["kind"], row["source"], None, state_label(row["state"]),
                 (row["note"] or "")[:_CELL_NOTE])
        for column, text in enumerate(cells):
            if text is None:
                continue
            item = QtGui.QTableWidgetItem(text)
            if column in (3, 6):
                item.setToolTip(row["source"] if column == 3 else row["note"])
            links.setItem(i, column, item)
        combo = QtGui.QComboBox(links)
        combo.setObjectName("FoamCADLayoutMode_" + row["link"])
        for mode in M.MODES:
            combo.addItem(tr(_MODE_TEXT.get(mode, mode)), mode)
        combo.setCurrentIndex(M.MODES.index(row["mode"]))
        combo.setToolTip(tr("Update mode: automatic follows the master on Update, manual only when selected, "
                         "frozen never until unfrozen or forced"))
        combo.activated.connect(
            lambda _index, name=row["link"], box=combo: set_mode(names=[name], mode=box.currentData()))
        links.setCellWidget(i, 4, combo)
        if row["link"] == keep_link:
            links.setCurrentCell(i, 0)
    for row in report["publishes"]:
        i = published.rowCount()
        published.insertRow(i)
        values = (row["interface"], row["kind"], row["source"], row["version"] or tr("unavailable"),
                  used_by_text(row["used_by"]))
        for column, text in enumerate(values):
            item = QtGui.QTableWidgetItem(text)
            if column == 3 and row["note"]:
                item.setToolTip(row["note"])
            published.setItem(i, column, item)
        if row["interface"] == keep_interface:
            published.setCurrentCell(i, 0)
    n_bad = sum(1 for r in report["consumes"] if r["state"] in ("missing", "cycle"))
    n_old = sum(1 for r in report["consumes"] if r["state"] == "stale")
    counts = tr("%d link(s): %d need repair, %d stale. %d published.") % (len(report["consumes"]), n_bad, n_old,
                                                                      len(report["publishes"]))
    for table in (links, published):  # D-B061-1: short cells take only the width they need
        table.resizeColumnsToContents()
    dock._foamcad_status.setText(status_text(counts, getattr(dock, "_foamcad_result", "")))
    return report


# ------------------------------------------------------------------ actions


def update(names=None, force=False):  # pragma: no cover - requires a GUI session
    """CAD.LAYOUT.UPDATE: every link (None) or the named ones."""
    show_layout_panel()
    params = {}
    if names:
        params["names"] = list(names)
    if force:
        params["force"] = True
    return _layout_call("CAD.LAYOUT.UPDATE", tr("Update"), **params)


def set_mode(names=None, mode=None):  # pragma: no cover - requires a GUI session
    """CAD.LAYOUT.UPDATE_MODE for the named links (the selected one when none are given)."""
    names = names or ([_selected_link()] if _selected_link() else None)
    if not names:
        _status(tr("select a link first"))
        return None
    if mode is None:
        _, QtGui = _qt()
        from .options_host import document_left  # noqa: PLC0415

        shown = [tr(_MODE_TEXT.get(m, m)) for m in M.MODES]
        before = FoamApp.ActiveDocument  # BUG-5047
        chosen, accepted = QtGui.QInputDialog.getItem(_window(), tr("Update Mode"), tr("Mode:"), shown, 0, False)
        if not accepted or document_left(before):
            return None
        mode = M.MODES[shown.index(chosen)]
    return _layout_call("CAD.LAYOUT.UPDATE_MODE", tr("Update mode"), mode=mode, names=list(names))


def publish(name=None, kind=None, source=None, replace=False, description=""):  # pragma: no cover - GUI
    """CAD.LAYOUT.PUBLISH: a form (name, kind, source, replace, description) unless the values are given.

    PLAN-024 W3-H (BUG-2980): the form has every key of the operation and is non-modal (D9)."""
    show_layout_panel()
    if not (name and kind and source):
        QtCore, QtGui = _qt()
        selected = FoamGui.Selection.getSelection()
        obj = selected[0] if selected else None
        dialog, layout, form = _dialog(tr("Publish Interface"))
        dialog.setObjectName("FoamCADLayoutPublishDialog")
        name_edit = QtGui.QLineEdit(obj.Label if obj is not None else "", dialog)
        name_edit.setObjectName("FoamCADLayoutPublish_name")
        kind_box = _choice_combo(dialog)
        kind_box.setObjectName("FoamCADLayoutPublish_kind")
        for k in M.KINDS:
            kind_box.addItem(k)
        source_edit = QtGui.QLineEdit(obj.Name if obj is not None else "", dialog)
        source_edit.setObjectName("FoamCADLayoutPublish_source")
        source_edit.setToolTip(tr("An object name, or Object.Property for a parameter (a spreadsheet alias)"))
        if obj is not None:
            kind_box.setCurrentIndex(M.KINDS.index(default_kind(obj.TypeId)))
        replace_box = QtGui.QCheckBox(tr("Replace an existing interface of this name"), dialog)
        replace_box.setObjectName("FoamCADLayoutPublish_replace")
        description_edit = QtGui.QLineEdit(description or "", dialog)
        description_edit.setObjectName("FoamCADLayoutPublish_description")
        description_edit.setPlaceholderText(tr("optional: what consumers should know about this interface"))
        form.addRow(tr("Name"), name_edit)
        form.addRow(tr("Kind"), kind_box)
        form.addRow(tr("Source"), source_edit)
        form.addRow(tr("Description"), description_edit)
        form.addRow("", replace_box)
        _ok_cancel(dialog, layout, tr("Publish"))
        dialog._foamcad_fields = {"name": name_edit, "kind": kind_box, "source": source_edit,
                                  "description": description_edit, "replace": replace_box}

        def apply():
            if not name_edit.text().strip():
                return tr("enter the interface name")
            if not source_edit.text().strip():
                return tr("name the source object (select it, or type its name)")
            name = name_edit.text().strip()
            params = {"name": name, "kind": kind_box.currentText(), "source": source_edit.text().strip()}
            if replace_box.isChecked():
                params["replace"] = True
            if description_edit.text().strip():
                params["description"] = description_edit.text().strip()

            def done(result):  # D-B060-6: a refusal stays in the form, so Replace can be ticked
                _report(result, tr("Publish %s") % name)
                try:
                    if result is not None and not result.succeeded:
                        setter = getattr(dialog, "_foamcad_set_invalid", None)
                        if setter is not None:
                            setter(result.message or tr("see the report view"))
                    else:
                        dialog.accept()
                except RuntimeError:  # the form was closed while the operation ran
                    pass

            call(invoke, "CAD.LAYOUT.PUBLISH", done, **params)
            return False

        return _open_form(dialog, apply)
    params = {"name": name, "kind": kind, "source": source}
    if replace:
        params["replace"] = True
    if description:
        params["description"] = description
    return _layout_call("CAD.LAYOUT.PUBLISH", tr("Publish %s") % name, **params)


def unpublish(name=None):  # pragma: no cover - requires a GUI session
    name = name or _selected_interface()
    if not name:
        _status(tr("select a published interface first"))
        return None
    return _layout_call("CAD.LAYOUT.UNPUBLISH", tr("Unpublish %s") % name, name=name)


def consume(interface=None, source=None, name=None, mode=None):  # pragma: no cover - requires a GUI session
    """CAD.LAYOUT.CONSUME: a dialog (master file, interface, local name, mode) unless the values are given."""
    show_layout_panel()
    if not (interface and source):
        QtCore, QtGui = _qt()
        dialog, layout, form = _dialog(tr("Consume Interface"))
        dialog.setObjectName("FoamCADLayoutConsumeDialog")
        file_edit = QtGui.QLineEdit(dialog)
        file_edit.setObjectName("FoamCADLayoutConsume_source")
        browse = QtGui.QPushButton(tr("Browse..."), dialog)
        row = QtGui.QHBoxLayout()
        row.addWidget(file_edit)
        row.addWidget(browse)
        interface_box = QtGui.QComboBox(dialog)
        interface_box.setObjectName("FoamCADLayoutConsume_interface")
        name_edit = QtGui.QLineEdit(dialog)
        name_edit.setObjectName("FoamCADLayoutConsume_name")
        name_edit.setPlaceholderText(tr("defaults to the interface name"))
        mode_box = QtGui.QComboBox(dialog)
        mode_box.setObjectName("FoamCADLayoutConsume_mode")
        for m in M.MODES:
            mode_box.addItem(tr(_MODE_TEXT.get(m, m)), m)
        note = QtGui.QLabel("", dialog)
        note.setWordWrap(True)

        def load(*_):
            interface_box.clear()
            info = M.read_fcstd(file_edit.text().strip()) if file_edit.text().strip() else None
            if info is None:
                note.setText(tr("Choose a saved master document (.foamcad)."))
                return
            for key, row_ in sorted(info["interfaces"].items()):
                interface_box.addItem(key)
                interface_box.setItemData(interface_box.count() - 1, "%s from %s" % (row_["kind"], row_["source"]),
                                          QtCore.Qt.ToolTipRole)
            note.setText(tr("%d interface(s) published.") % len(info["interfaces"]))

        def pick(*_):
            path = _file_dialog("open", dialog, "Master document", "FoamCAD documents (*.foamcad *.FCStd)", key="document")
            if path:
                file_edit.setText(path)
                load()

        browse.clicked.connect(pick)
        file_edit.editingFinished.connect(load)
        form.addRow(tr("Master file"), row)
        form.addRow(tr("Interface"), interface_box)
        form.addRow(tr("Local name"), name_edit)
        form.addRow(tr("Update mode"), mode_box)
        layout.addWidget(note)
        _ok_cancel(dialog, layout, tr("Consume"))
        from .options_host import document_left  # noqa: PLC0415

        before = FoamApp.ActiveDocument  # BUG-5047
        if not dialog.exec() or document_left(before):
            return None
        source, interface = file_edit.text().strip(), interface_box.currentText()
        name = name_edit.text().strip() or None
        mode = mode_box.currentData()
    params = {"interface": interface, "source": source}
    if name:
        params["name"] = name
    if mode:
        params["mode"] = mode
    return _layout_call("CAD.LAYOUT.CONSUME", tr("Consume %s") % interface, **params)


def where_used(search=None):  # pragma: no cover - requires a GUI session
    """CAD.LAYOUT.WHERE_USED: who consumes this document's interfaces, scanning ``search`` (folders).

    PLAN-024 W3-H (BUG-2981, audit proposed 011): without ``search`` a form asks for the folders, defaulting
    to this document's own folder; a folder that does not exist is refused with its name. The answer is the
    facade's (the panel's tables render its layout_where_used artifact), not a second read."""
    dock = show_layout_panel()
    if search is not None:
        folders = [str(f) for f in search]
        problem = search_problem(folders)
        if problem:
            _status(tr("Where used: %s") % problem)
            return problem
        dock._foamcad_search = folders

        def done(result):
            report = _payload(result, "layout_where_used") if result is not None else None
            if report is not None:
                refresh(report)
                users = sum(len(r.get("used_by") or ()) for r in report.get("publishes", ()))
                _status(tr("Where used: %d interface(s) published, %d use(s) found in %s") % (
                    len(report.get("publishes", ())), users, "; ".join(folders) or tr("this document's folder")))
            else:
                _report(result, tr("Where used"))

        params = {"search": folders} if folders else {}
        call(invoke, "CAD.LAYOUT.WHERE_USED", done, **params)
        return None
    _, QtGui = _qt()
    dialog, layout, form = _dialog(tr("Where Used"))
    dialog.setObjectName("FoamCADLayoutWhereUsedDialog")
    doc = FoamApp.ActiveDocument
    here = os.path.dirname(getattr(doc, "FileName", "") or "") if doc is not None else ""
    folders_edit = QtGui.QLineEdit("; ".join(getattr(dock, "_foamcad_search", None) or ([here] if here else [])),
                                   dialog)
    folders_edit.setObjectName("FoamCADLayoutWhereUsed_search")
    folders_edit.setPlaceholderText(tr("folders to scan for consumers, separated by ;"))
    browse = QtGui.QPushButton(tr("Add folder..."), dialog)
    browse.setObjectName("FoamCADLayoutWhereUsed_browse")

    def add_folder(*_):
        folder = _file_dialog("folder", dialog, tr("Folder with consumer documents"), key="document")
        if folder:
            folders_edit.setText("; ".join(search_folders(folders_edit.text()) + [folder]))

    browse.clicked.connect(add_folder)
    row = QtGui.QHBoxLayout()
    row.addWidget(folders_edit)
    row.addWidget(browse)
    form.addRow(tr("Search"), row)
    _ok_cancel(dialog, layout, tr("Find users"))
    dialog._foamcad_keeps_verb = True  # D-B061-5: the button starts the search; the card host keeps its name
    dialog._foamcad_fields = {"search": folders_edit}
    return _open_form(dialog, lambda: where_used(search_folders(folders_edit.text())))


def repair(action=None, name=None, source=None, interface=None, search=None):  # pragma: no cover - GUI
    """CAD.LAYOUT.REPAIR on a link: locate (lists candidates), repoint, or break.

    PLAN-024 W3-H (BUG-2981): unless the values are given (``action`` with the name, and the source for a
    re-point), a non-modal form asks for every key of the operation: the link, the action, the master file,
    the interface and the folders Locate searches. Locate fills the master-file field with the candidates
    it found, so Done then re-points to the chosen one."""
    show_layout_panel()
    if not (name and action in REPAIR_ORDER and (action != "repoint" or source)):
        # the panel's buttons and the ribbon: the form, preset to the selected link and the button's action
        return _repair_form(action or "locate", name or _selected_link(), source, interface, search)
    if action == "break":
        return _layout_call("CAD.LAYOUT.REPAIR", tr("Break %s") % name, name=name, action="break")
    if action == "locate":
        params = {"name": name, "action": "locate"}
        if search:
            params["search"] = list(search)
        return invoke("CAD.LAYOUT.REPAIR", then=lambda result: _report(result, tr("Locate %s") % name), **params)
    params = {"name": name, "action": "repoint", "source": source}
    if interface:
        params["interface"] = interface
    return _layout_call("CAD.LAYOUT.REPAIR", tr("Re-point %s") % name, **params)


def _repair_form(action, name, source, interface, search):  # pragma: no cover - requires a GUI session
    """The Repair form (see `repair`)."""
    QtCore, QtGui = _qt()
    dock = _find_dock(_DOCK_NAME)
    dialog, layout, form = _dialog(tr("Repair Link"))
    dialog.setObjectName("FoamCADLayoutRepairDialog")
    link_box = QtGui.QComboBox(dialog)  # the document's own link names, never translated
    link_box.setObjectName("FoamCADLayoutRepair_name")
    table = dock._foamcad_links if dock is not None else None
    names = [table.item(r, 0).text() for r in range(table.rowCount()) if table.item(r, 0)] if table else []
    link_box.addItems(names)
    if name in names:
        link_box.setCurrentIndex(names.index(name))
    action_box = QtGui.QComboBox(dialog)
    action_box.setObjectName("FoamCADLayoutRepair_action")
    for code, label in zip(REPAIR_ORDER, ("Locate the moved master", "Re-point to another master",
                                          "Break the link (keep the geometry)")):
        action_box.addItem(tr(label), code)
    action_box.setCurrentIndex(REPAIR_ORDER.index(action) if action in REPAIR_ORDER else 0)
    source_box = QtGui.QComboBox(dialog)
    source_box.setEditable(True)
    source_box.setObjectName("FoamCADLayoutRepair_source")
    source_box.setEditText(source or "")
    browse = QtGui.QPushButton(tr("Browse..."), dialog)
    browse.setObjectName("FoamCADLayoutRepair_browse")

    def pick(*_):
        path = _file_dialog("open", dialog, tr("Master document"), "FoamCAD documents (*.foamcad *.FCStd)",
                            key="document")
        if path:
            source_box.setEditText(path)

    browse.clicked.connect(pick)
    source_row = QtGui.QHBoxLayout()
    source_row.addWidget(source_box)
    source_row.addWidget(browse)
    interface_edit = QtGui.QLineEdit(interface or "", dialog)
    interface_edit.setObjectName("FoamCADLayoutRepair_interface")
    interface_edit.setPlaceholderText(tr("keep the link's interface"))
    search_edit = QtGui.QLineEdit("; ".join(search or ()), dialog)
    search_edit.setObjectName("FoamCADLayoutRepair_search")
    search_edit.setPlaceholderText(tr("folders to search, separated by ; (default: the link's folders)"))
    form.addRow(tr("Link"), link_box)
    form.addRow(tr("Action"), action_box)
    form.addRow(tr("Master file"), source_row)
    form.addRow(tr("Interface"), interface_edit)
    form.addRow(tr("Search"), search_edit)
    note = QtGui.QLabel("", dialog)
    note.setWordWrap(True)
    layout.addWidget(note)

    def retune(*_):
        code = action_box.currentData()
        source_box.setEnabled(code == "repoint")
        browse.setEnabled(code == "repoint")
        interface_edit.setEnabled(code == "repoint")
        search_edit.setEnabled(code == "locate")
        tool_guidance.set_note(
            note, tr("Locate searches by document id; it changes nothing.") if code == "locate" else "",
            {"locate": tr("Locate searches for the master by its document id; it changes nothing. "
                          "The candidates fill Master file, and Done then re-points to the one chosen."),
             "repoint": tr("The link follows this file (and interface) from now on."),
             "break": tr("The geometry stays as an independent copy and no longer follows the master.")
             }.get(code, ""))

    action_box.currentIndexChanged.connect(retune)
    retune()
    _ok_cancel(dialog, layout, tr("Repair"))
    dialog._foamcad_fields = {"name": link_box, "action": action_box, "source": source_box,
                              "interface": interface_edit, "search": search_edit}

    def located(result, link):
        found = _payload(result, "layout_repair")
        candidates = (found or {}).get("candidates") or []
        if not candidates:
            _report(result, tr("Locate %s: no candidate found; choose the master file and re-point") % link)
            try:
                action_box.setCurrentIndex(REPAIR_ORDER.index("repoint"))
            except RuntimeError:  # the form was closed meanwhile
                pass
            return
        _report(result, tr("Locate %s: %d candidate(s)") % (link, len(candidates)))
        try:
            source_box.clear()
            for candidate in candidates:
                source_box.addItem(candidate_text(candidate), candidate["path"])
            source_box.setCurrentIndex(0)
            source_box.setEditText(candidates[0]["path"])
            action_box.setCurrentIndex(REPAIR_ORDER.index("repoint"))
            hint = getattr(dialog, "_foamcad_status_label", None)
            if hint is not None:  # D-B060-8: Locate only found; say that the next Done re-points
                hint.setText(tr("%d candidate(s) found and filled in Master file: press Done again to re-point "
                                "the link") % len(candidates))
            dialog.show()
        except RuntimeError:  # the form was closed meanwhile
            pass

    def apply():
        folders = search_folders(search_edit.text())
        if action_box.currentData() == "locate":
            problem = search_problem(folders)
            if problem:
                return problem
        params = repair_request(link_box.currentText(), action_box.currentData(), chosen_source(source_box),
                                interface_edit.text(), folders)
        if params["action"] == "locate":
            invoke("CAD.LAYOUT.REPAIR", then=lambda result: located(result, params["name"]), **params)
            return False  # the form stays open for the candidates
        _layout_call("CAD.LAYOUT.REPAIR", tr("Repair %s (%s)") % (params["name"], params["action"]), **params)
        return None

    form_dialog = _open_form(dialog, apply)
    return form_dialog


def entry_points():
    """Name -> callable for ``commands_layout``."""
    return {
        "panel": show_layout_panel,
        "where_used": where_used,
        "publish": publish,
        "unpublish": unpublish,
        "consume": consume,
        "update": update,
        "mode": set_mode,
        "repair": lambda: repair(),
    }


def _choice_combo(parent):  # pragma: no cover - GUI
    """BUG-2459: a combo of fixed words, drawn as tr(word) and read (currentText/setCurrentText/findText) as the
    word itself; readers connect currentIndexChanged, never currentTextChanged (options_host.choice_combo)."""
    try:
        from .options_host import choice_combo  # noqa: PLC0415
    except ImportError:
        from options_host import choice_combo  # type: ignore[no-redef]  # noqa: PLC0415
    return choice_combo(parent)
