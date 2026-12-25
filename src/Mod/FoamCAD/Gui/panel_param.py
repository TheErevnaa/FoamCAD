# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Parameters workspace panel and its dialogs (Master Plan §5.5, FC8).

Same rule as `panel.py`: **a panel renders and interacts, it never decides**.
The table below is `Facade.parameters()` -- §15.9's read model, so opening and
refreshing this dock mutates nothing; every button that *does* something ends
in `commands.invoke`; no formula is evaluated here and no unit is converted
here.
A parameter panel is a particularly tempting place to start a second
implementation -- "just show what the length would become" is one line -- and
that line is the one §3.5 exists to stop.

Three things in this file are load-bearing rather than decorative:

  * **The stored value is canonical, the authored unit is not.** A parameter
    written as `1 in` is stored as `25.4` with `unit="in"`. So every value the
    table shows is labelled with `canonical_unit()`, and the entry fields open
    on the canonical unit with the others merely offered. Pairing a canonical
    magnitude with an authored unit label is a factor-of-25.4 error that
    requires no arithmetic to commit.

  * **§14.1 driven parameters are not editable.** The Feature Browser already
    marks them; their Value cell is read-only, and its tooltip says why rather
    than hiding the row. A control that overwrote a formula would be reverted by the
    next evaluation with the user believing the value took.

  * **§3.8 before §14.3.** `PARAM.SET` and `PARAM.REGENERATE` both modify.
    With Rebuild on Enter ticked (the default, A6-10) a typed value is applied
    at once as one reversible PARAM.REGENERATE. Unticked, typed values build a
    pending design point; the panel states what it will change and waits for
    Apply Variant or Set Only.
    Apply additionally brackets the rebuild with `PARAM.COMPARE` so the
    before/after measurement is the committed query's, not the panel's.
    (TI-F-018: this is one panel flow, not a Set/Variant dialog, a confirm box
    and a result box per variant.)

Qt is imported lazily and defensively, like every other panel here: these
modules must import in a GUI-less session, and a Qt failure must never take the
workbench down.
"""

from __future__ import annotations

import FoamApp
import FoamGui

try:  # pragma: no cover - depends on which import path FoamCAD used
    from .commands import invoke
    from .family_async import call
    from .commands_param import (
        artifact_payload,
        batch_entries,
        binding_summary,
        canonical_unit,
        cell_value,
        change_disclosure,
        comparison_lines,
        CONFIG_PROPERTIES,
        IMPACT_FLAGS,
        assignment_map,
        bind_default,
        config_matrix,
        config_request,
        configuration_rows,
        editability,
        export_path_problem,
        impact_payload,
        INTERNAL_OBJECTS,
        name_list,
        study_points,
        outcome_text,
        parameter_rows,
        rename_payload,
        suppressible_features,
        units_for,
        value_payload,
    )
    from .panel import _dock, _find_dock
except ImportError:  # pragma: no cover
    from commands import invoke
    from family_async import call
    from commands_param import (
        artifact_payload,
        batch_entries,
        binding_summary,
        canonical_unit,
        cell_value,
        change_disclosure,
        comparison_lines,
        CONFIG_PROPERTIES,
        IMPACT_FLAGS,
        assignment_map,
        bind_default,
        config_matrix,
        config_request,
        configuration_rows,
        editability,
        export_path_problem,
        impact_payload,
        INTERNAL_OBJECTS,
        name_list,
        study_points,
        outcome_text,
        parameter_rows,
        rename_payload,
        suppressible_features,
        units_for,
        value_payload,
    )
    from panel import _dock, _find_dock

from foamcad.param import check_constraints, check_formula, row_errors  # noqa: E402
from foamcad.param.slider import NONE as _NO_SLIDER, PREVIEW_STEPS, control_for, ranged  # noqa: E402
from foamcad.param import equations as _equations  # noqa: E402
try:  # BUG-2459: display text follows the interface language
    from .i18n import inline, kernel_words, tr
    from .number_box import number_spin_box
    from . import tool_guidance
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import inline, kernel_words, tr  # type: ignore[no-redef]
    from number_box import number_spin_box  # type: ignore[no-redef]
    import tool_guidance  # type: ignore[no-redef]

try:  # PLAN-028 PS-1: parameter sliders and the range preview
    from . import param_sliders as _sliders
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import param_sliders as _sliders  # type: ignore[no-redef]

_DOCK_NAME = "FoamCADParameters"

#: The comparison baseline, held by the GUI because the handler will not hold
#: it. The matrix row says so in as many words -- "Stateless: baselines are the
#: caller's to keep" -- and FoamStudy owns design points (§2.3), so a private
#: variant database here would be a second one that drifts from the study's.
_BASELINE = [None]
_BASELINE_DOC = [None]  # D-B059-4: the document the baseline was captured in; another model holds none

#: §14.2's parameter types, in the order the enum declares them.
_TYPES = ("continuous", "integer", "discrete", "boolean", "categorical")  # i18n-ok: values sent

#: §14.2's dimensions, as `param/handlers._CONVERTERS` accepts them.
_DIMENSIONS = ("length", "angle", "area", "volume", "scalar")  # i18n-ok: values sent

_COLUMNS = (
    "Parameter",
    "Export name",
    "Type",
    "Value",
    "Slider",  # PLAN-028 PS-1: min [slider] max for a ranged parameter, a spin box for an integer one
    "Unit",
    "Range",
    "Min",  # PLAN-028 PS-1: the range edits in place (PARAM.REPLACE); the slider follows at once
    "Max",
    "Expression",
    "Binding",
    "Topology",
    "Error",
    "Group",  # BUG-2734: the part or category PARAM.REGISTER filed it under
)


try:  # pragma: no cover - depends on which import path FoamCAD used
    from .panel import _edit_guarded, guard_table_edits
    from .panel import follow_document as _follow_document
except ImportError:  # pragma: no cover
    from panel import _edit_guarded, guard_table_edits  # type: ignore[no-redef]
    from panel import follow_document as _follow_document  # type: ignore[no-redef]


def _qt():
    from PySide import QtCore, QtGui  # noqa: PLC0415 - FoamCAD's Qt shim

    return QtCore, QtGui


def _window():
    return FoamGui.getMainWindow()


# ------------------------------------------------------------- the dock


def show_parameters_panel():  # pragma: no cover - requires a GUI session
    """Open (or focus) the Parameters dock (§5.5)."""
    _, QtGui = _qt()

    dock, body, is_new = _dock(_DOCK_NAME, tr("FoamCAD Parameters"))
    if is_new:
        layout = QtGui.QVBoxLayout(body)

        table = QtGui.QTableWidget(0, len(_COLUMNS), body)
        table.setHorizontalHeaderLabels([tr(c) for c in _COLUMNS])
        table.setSelectionBehavior(QtGui.QAbstractItemView.SelectRows)
        table.setSelectionMode(QtGui.QAbstractItemView.SingleSelection)
        # Only the Value cell of an editable row accepts edits (`refresh`
        # sets the flags); an edit becomes a pending design point, never a
        # write, so §3.8's disclosure still comes first (TI-F-018).
        table.setEditTriggers(
            QtGui.QAbstractItemView.DoubleClicked
            | QtGui.QAbstractItemView.EditKeyPressed
            | QtGui.QAbstractItemView.AnyKeyPressed
        )
        table.verticalHeader().setVisible(False)
        # D-B059-5: squeezed to 58 px the table showed one row; it keeps room for four
        table.setMinimumHeight(table.horizontalHeader().sizeHint().height() + 4 * table.verticalHeader()
                               .defaultSectionSize() + 2 * table.frameWidth())
        layout.addWidget(table)

        # PLAN-028 PS-1: the Sliders view, only the ranged parameters, compactly
        sliders = QtGui.QTableWidget(0, len(_SLIDER_COLUMNS), body)
        sliders.setObjectName("FoamCADParamSliders")
        sliders.setHorizontalHeaderLabels([tr(c) for c in _SLIDER_COLUMNS])
        sliders.setEditTriggers(QtGui.QAbstractItemView.NoEditTriggers)
        sliders.verticalHeader().setVisible(False)
        sliders.setVisible(False)
        layout.addWidget(sliders)
        dock._foamcad_sliders = sliders

        status = QtGui.QLabel("", body)
        status.setWordWrap(True)
        layout.addWidget(status)

        # §3.10 and §14.1 in the UI rather than only in a comment.
        note = QtGui.QLabel(body)
        tool_guidance.set_note(
            note, tr("Type new values in the Value column."),
            tr("Values are shown in FoamCAD's canonical units (mm, deg) whatever "
            "unit they were authored in. Type new values into the Value column "
            "(e.g. 70 or 2 in). With Rebuild on Enter ticked, Enter rebuilds the "
            "model with the value as one reversible revision; untick it to collect "
            "several values, see what they will change (§3.8) and apply them together. "
            "A parameter with a formula is driven and cannot be set directly (§14.1)."))
        note.setWordWrap(True)
        layout.addWidget(note)

        # A6-10: a typed value applies on Enter, as in the reference CAD tools.
        auto = QtGui.QCheckBox(tr("Rebuild on Enter"), body)
        auto.setObjectName("FoamCADParamAutoRebuild")
        auto.setChecked(True)
        auto.setToolTip(tr("Rebuild the model as soon as a value is typed (PARAM.REGENERATE, one undo step); "
                        "untick to collect values and use Apply Variant or Set Only"))
        layout.addWidget(auto)
        _build_slider_bar(body, layout, dock)

        # BUG-2478: values set but not regenerated (Set Only, or a refused rebuild), and the two ways back in step.
        stale = QtGui.QWidget(body)
        stale.setObjectName("FoamCADParamRegeneratePending")
        stale_layout = QtGui.QHBoxLayout(stale)
        stale_layout.setContentsMargins(0, 0, 0, 0)
        stale_icon = QtGui.QLabel(stale)
        stale_icon.setPixmap(stale.style().standardIcon(QtGui.QStyle.SP_MessageBoxWarning).pixmap(16, 16))
        stale_layout.addWidget(stale_icon)
        stale_text = QtGui.QLabel("", stale)
        stale_text.setObjectName("FoamCADParamRegeneratePendingText")
        stale_text.setWordWrap(True)
        stale_text.setStyleSheet("color: #c0392b")
        stale_layout.addWidget(stale_text, 1)
        stale_buttons = {}
        for name, label, slot, tip in (
            ("FoamCADParamRegenerateNow", "Regenerate", regenerate_now,
             "Rebuild the model with the current values (PARAM.REGENERATE, one undo step)"),
            ("FoamCADParamRevertToModel", "Revert to the model's values", revert_to_model,
             "Put every changed parameter back to the value the model is built with, in one undo step"),
        ):
            button = QtGui.QPushButton(tr(label), stale)
            button.setObjectName(name)
            button.setToolTip(tr(tip))
            button.clicked.connect(lambda *_, call=slot: call())
            stale_layout.addWidget(button)
            stale_buttons[name] = button
        stale.setVisible(False)
        layout.addWidget(stale)
        dock._foamcad_stale_box = stale
        dock._foamcad_stale_text = stale_text
        dock._foamcad_revert_button = stale_buttons["FoamCADParamRevertToModel"]

        try:  # BUG-2478: an undo / redo can put a parameter back in or out of step with the model
            from .history_observer import after_history  # noqa: PLC0415
        except ImportError:  # pragma: no cover
            from history_observer import after_history  # type: ignore[no-redef]  # noqa: PLC0415
        after_history(_after_history)

        # The pending design point: §3.8's disclosure and the one decision,
        # in the panel rather than in a confirm box (TI-F-018).
        pending = QtGui.QWidget(body)
        pending_layout = QtGui.QVBoxLayout(pending)
        pending_layout.setContentsMargins(0, 0, 0, 0)
        disclosure = QtGui.QLabel("", pending)
        disclosure.setWordWrap(True)
        pending_layout.addWidget(disclosure)
        pending_buttons = QtGui.QHBoxLayout()
        for label, slot, tip in (
            ("Apply Variant", apply_variant,
             "Rebuild the model with these values in one reversible "
             "transaction, measured before and after (PARAM.REGENERATE)"),
            ("Set Only", set_only,
             "Store these values in the parameter set without rebuilding "
             "the model (PARAM.SET)"),
            ("Discard", discard_pending, "Forget the typed values"),
        ):
            button = QtGui.QPushButton(tr(label), pending)
            button.setToolTip(tr(tip))
            button.clicked.connect(lambda *_, call=slot: call())
            pending_buttons.addWidget(button)
        pending_layout.addLayout(pending_buttons)
        pending.setVisible(False)
        layout.addWidget(pending)

        # A6-12: Register, Edit Definition, Unregister and Bind open here, in the panel, not as modal dialogs.
        inline = QtGui.QWidget(body)
        inline.setObjectName("FoamCADParamInlineForm")
        inline_layout = QtGui.QVBoxLayout(inline)
        inline_layout.setContentsMargins(0, 0, 0, 0)
        inline_error = QtGui.QLabel("", inline)
        inline_error.setObjectName("FoamCADParamInlineError")
        inline_error.setWordWrap(True)
        inline_error.setStyleSheet("color: #c0392b")
        inline_layout.addWidget(inline_error)
        inline.setVisible(False)
        layout.addWidget(inline)
        dock._foamcad_inline_host = inline
        dock._foamcad_inline_error = inline_error
        dock._foamcad_inline = None

        buttons = QtGui.QGridLayout()
        actions = (
            ("Refresh", refresh),
            ("Register...", register_parameter),
            ("Bind Property...", bind_property),
            ("Bind Sketch...", bind_sketch),
            ("Bind Spreadsheet...", bind_spreadsheet),
            ("Bind Direct Edit...", bind_direct_edit),
            ("Edit Definition...", replace_parameter),
            ("Unregister...", unregister_parameter),
            ("Compare...", compare),
            ("Study Contract...", study_contract),
        )
        for index, (label, slot) in enumerate(actions):
            button = QtGui.QPushButton(tr(label), body)
            button.clicked.connect(lambda *_, call=slot: call())
            buttons.addWidget(button, index // 5, index % 5)
        layout.addLayout(buttons)

        _build_batch_group(body, layout, dock)
        _build_equations_group(body, layout, dock)
        _build_config_group(body, layout, dock)
        _build_study_group(body, layout, dock)

        dock._foamcad_table = table
        dock._foamcad_status = status
        dock._foamcad_pending = {}
        dock._foamcad_pending_doc = FoamApp.ActiveDocument
        dock._foamcad_study_doc = FoamApp.ActiveDocument  # D-B059-2
        dock._foamcad_pending_box = pending
        dock._foamcad_disclosure = disclosure
        dock._foamcad_auto_rebuild = auto
        table.itemChanged.connect(_value_edited)
        guard_table_edits(dock, [table])  # BUG-2430 class: Generate Variant's value editor survives a refresh
        # D-B059-5: the body scrolls inside the dock; at its full height it grew the main window (1293 px and more)
        scroll = QtGui.QScrollArea(dock)
        scroll.setObjectName("FoamCADParamScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtGui.QFrame.NoFrame)
        scroll.setWidget(body)
        dock.setWidget(scroll)

    refresh()
    _follow_document(_DOCK_NAME, _switched)
    _watch_agent_commits()
    return dock


def _switched(dock):  # pragma: no cover - requires a GUI session
    """D-B059-2: the study belongs to the model it was set up on; another model starts with none."""
    document = FoamApp.ActiveDocument
    if dock._foamcad_study_doc is not document:
        dock._foamcad_study_axes.setRowCount(0)
        dock._foamcad_study_results.setRowCount(0)
        dock._foamcad_study_results.setColumnCount(0)
        dock._foamcad_study_summary.setText("")
        dock._foamcad_study_all.setChecked(False)
        for field in (dock._foamcad_study_objects, dock._foamcad_study_export):
            field.clear()
        dock._foamcad_study_points.clear()
        dock._foamcad_study_result = None
    dock._foamcad_study_doc = document
    refresh()


_AGENT_WATCH = [False, False]  # registered, a re-read already queued


def _watch_agent_commits():  # pragma: no cover - requires a GUI session
    """D-B059-2: a parameter registered through the agent route showed only after Refresh. Every commit rewrites the
    document's workflow property; the panel re-reads then, and redraws only when the parameter set changed."""
    if _AGENT_WATCH[0]:
        return
    try:
        from .history_observer import after_workflow_write  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from history_observer import after_workflow_write  # type: ignore[no-redef]  # noqa: PLC0415

    def written(document):
        if document is not FoamApp.ActiveDocument or _AGENT_WATCH[1]:
            return
        _AGENT_WATCH[1] = True
        QtCore, _ = _qt()
        QtCore.QTimer.singleShot(0, _reread_if_changed)

    after_workflow_write(written)
    _AGENT_WATCH[0] = True


def _reread_if_changed():  # pragma: no cover - requires a GUI session
    _AGENT_WATCH[1] = False
    dock = _find_dock(_DOCK_NAME)
    if dock is None or FoamApp.ActiveDocument is None:
        return
    if repr(parameter_rows()) != getattr(dock, "_foamcad_rows_key", None):
        refresh()


def _after_history(document):  # pragma: no cover - requires a GUI session
    """BUG-2478: once an undo / redo has re-synced the facade, re-read the parameters (after the signal returns)."""
    if document is FoamApp.ActiveDocument and _find_dock(_DOCK_NAME) is not None:
        QtCore, _ = _qt()
        QtCore.QTimer.singleShot(0, refresh)


def _drop_foreign_pending(dock):  # pragma: no cover - requires a GUI session
    """Typed values belong to the document they were typed against (PLAN-015 N9-11a, BUG-1511).

    Parameters are matched by name, so values typed for document A would otherwise be applied to
    document B's same-named parameters after a switch. Switching drops them and says so.
    """
    document = FoamApp.ActiveDocument
    if dock._foamcad_pending and dock._foamcad_pending_doc is not document:
        dock._foamcad_pending.clear()
        dock._foamcad_pending_box.setVisible(False)
        dock._foamcad_status.setText(tr("Typed values were discarded: the active document changed."))
    dock._foamcad_pending_doc = document


def refresh():  # pragma: no cover - requires a GUI session
    """`_refresh_now`, or once the open value editor closes (BUG-2430 class: a rebuild closed the editor)."""
    dock = _find_dock(_DOCK_NAME)
    if dock is None:
        return None
    _edit_guarded(dock, "refresh", _refresh_now)
    return dock


def _refresh_now():  # pragma: no cover - requires a GUI session
    """Re-read the parameter set from the Facade and render it.

    A pure read: `parameter_rows()` is `Facade.parameters()`, §15.9's read
    model, so the head does not move and the journal gains no entry however
    many times this runs. `show_parameters_panel` calls it on every open, and a
    dock that cost a revision to look at made the revision graph a record of
    who opened which panel.
    """
    QtCore, QtGui = _qt()
    dock = _find_dock(_DOCK_NAME)
    if dock is None:
        return None

    table = dock._foamcad_table
    if _sliders.dragging():  # PLAN-028 PS-1: re-rendering would delete the slider under the mouse
        QtCore.QTimer.singleShot(200, refresh)
        return dock
    _sliders.reset()
    _drop_foreign_pending(dock)
    if FoamApp.ActiveDocument is None:
        table.setRowCount(0)
        dock._foamcad_sliders.setRowCount(0)
        dock._foamcad_stale_box.setVisible(False)
        dock._foamcad_status.setText(tr("no active document"))
        return dock

    rows = parameter_rows()
    dock._foamcad_rows_key = repr(rows)  # D-B059-2: what an agent commit is compared against
    errors = row_errors(rows)
    pending = dock._foamcad_pending
    table.blockSignals(True)
    table.setRowCount(len(rows))
    bound = 0
    driven = 0
    for index, row in enumerate(rows):
        if (row.get("binding") or {}).get("kind", "none") != "none":
            bound += 1
        if row.get("formula"):
            driven += 1
        minimum = row.get("minimum")
        maximum = row.get("maximum")
        values = (
            row.get("display_name", ""),
            row.get("export_name", ""),
            row.get("type", ""),
            row.get("value", ""),
            "",
            canonical_unit(row),
            "%s .. %s" % (
                "-inf" if minimum is None else minimum,
                "+inf" if maximum is None else maximum,
            ),
            "" if minimum is None else minimum,
            "" if maximum is None else maximum,
            row.get("formula", ""),
            binding_summary(row),
            "may change topology" if row.get("may_change_topology") else "",
            "; ".join(t for t in (errors.get(row.get("export_name", ""), ""), pending_note(row),
                       kernel_words(row.get("binding_problem", ""))) if t),
            row.get("group", "") or "",
        )
        for column, value in enumerate(values):
            item = QtGui.QTableWidgetItem(str(value))
            if column == 0:
                # Identity travels by param_id, never by display name (§12.18).
                item.setData(QtCore.Qt.UserRole, row.get("param_id", ""))
            flags = item.flags() & ~QtCore.Qt.ItemIsEditable
            if column == _NAME_COLUMN:
                # BUG-2331: the name renames in place (F2 / double-click), PARAM.RENAME on Enter.
                flags |= QtCore.Qt.ItemIsEditable
                item.setToolTip(tr("Press F2 or double-click to rename; the export name follows"))
            if column == _VALUE_COLUMN:
                editable, reason = editability(row)
                if editable:
                    flags |= QtCore.Qt.ItemIsEditable
                    item.setToolTip(tr("Type a new value, e.g. 70 or 2 in"))
                else:
                    item.setToolTip(reason)
                typed = pending.get(row.get("export_name", ""))
                if typed is not None:
                    item.setText(typed[1])
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                if row.get("regenerate_pending"):
                    # BUG-2478: the value is set, the model is still built with model_value
                    item.setIcon(table.style().standardIcon(QtGui.QStyle.SP_MessageBoxWarning))
                    item.setForeground(QtGui.QBrush(QtGui.QColor("#c0392b")))
                    item.setToolTip("%s\n%s" % (item.toolTip(), pending_note(row)))
            if column == _ERROR_COLUMN and value:
                item.setForeground(QtGui.QBrush(QtGui.QColor("#c0392b")))
                item.setToolTip(str(value))
            if column in (_MIN_COLUMN, _MAX_COLUMN):
                if str(row.get("type", "continuous")) in ("boolean", "categorical"):  # i18n-ok: type names
                    item.setToolTip(tr("a boolean or categorical parameter has no range"))
                else:
                    flags |= QtCore.Qt.ItemIsEditable
                    item.setToolTip(tr("Type the bound (e.g. 10 or 2 in); empty removes it. A parameter with "
                                       "both bounds gets a slider"))
            if column == _SLIDER_COLUMN:
                kind, reason = control_for(row)
                item.setToolTip(reason if kind == _NO_SLIDER else "")
            if column == _EXPRESSION_COLUMN and value:
                item.setToolTip(tr("Unit-aware expression (e.g. 2*width + 10 mm); "
                                "change it with Edit Definition"))
            item.setFlags(flags)
            table.setItem(index, column, item)
    table.blockSignals(False)
    _render_sliders(dock, rows)
    table.resizeColumnsToContents()
    _show_pending(rows)
    _show_regenerate_pending(dock, rows)
    refresh_equations()
    refresh_configs()

    dock._foamcad_status.setText(
        tr("%d parameter(s): %d bound, %d driven by a formula") % (len(rows), bound, driven)
        if rows
        else tr("no parameters registered in this document")
    )
    return dock


_NAME_COLUMN = _COLUMNS.index("Parameter")
_VALUE_COLUMN = _COLUMNS.index("Value")
_EXPRESSION_COLUMN = _COLUMNS.index("Expression")
_ERROR_COLUMN = _COLUMNS.index("Error")
_SLIDER_COLUMN = _COLUMNS.index("Slider")
_MIN_COLUMN = _COLUMNS.index("Min")
_MAX_COLUMN = _COLUMNS.index("Max")
_EXPORT_COLUMN = _COLUMNS.index("Export name")


def _row_at(table, index):  # pragma: no cover - requires a GUI session
    QtCore, _ = _qt()
    item = table.item(index, 0)
    param_id = item.data(QtCore.Qt.UserRole) if item is not None else None
    for row in parameter_rows():
        if row.get("param_id", "") == param_id:
            return row
    return None


def _value_edited(item):  # pragma: no cover - requires a GUI session
    """A typed value joins the pending design point, applied at once when Rebuild on Enter is ticked."""
    QtCore, QtGui = _qt()
    dock = _find_dock(_DOCK_NAME)
    if dock is not None and item.column() == _NAME_COLUMN:
        _name_edited(dock, item)
        return
    if dock is None or item.column() not in (_VALUE_COLUMN, _MIN_COLUMN, _MAX_COLUMN):
        return
    row = _row_at(dock._foamcad_table, item.row())
    if row is None:
        return
    name = row.get("export_name", "")
    if item.column() in (_MIN_COLUMN, _MAX_COLUMN):
        _range_edited(dock, item, row)
        return
    refusal = ""
    try:
        dock._foamcad_pending_doc = FoamApp.ActiveDocument
        dock._foamcad_pending[name] = cell_value(row, item.text())
    except ValueError as exc:
        refusal = kernel_words(exc)
        dock._foamcad_pending.pop(name, None)
        _status("%s: %s" % (row.get("display_name", ""), kernel_words(exc)))
    # Updated in place: re-rendering the table would delete this item while
    # its own itemChanged signal is still being delivered.
    typed = dock._foamcad_pending.get(name)
    table = dock._foamcad_table
    table.blockSignals(True)
    if not refusal:
        item.setText(typed[1] if typed is not None else str(row.get("value", "")))
    font = item.font()
    font.setBold(typed is not None)
    item.setFont(font)
    # Refused inline: the cell keeps what was typed, in red, with the reason;
    # nothing is kept as pending.
    if refusal:
        item.setForeground(QtGui.QBrush(QtGui.QColor("#c0392b")))
        item.setToolTip(tr("refused: {refusal}").format(refusal=refusal))
    else:
        item.setData(QtCore.Qt.ForegroundRole, None)
        item.setToolTip(tr("Type a new value, e.g. 70 or 2 in"))
    table.blockSignals(False)
    _show_pending()
    if edit_commit(dock._foamcad_auto_rebuild.isChecked(), bool(refusal), typed is not None) == "apply":
        # Queued: the rebuild refreshes the table, which must not happen inside this item's own signal.
        QtCore.QTimer.singleShot(0, apply_variant)


def edit_commit(auto_rebuild, refused, pending) -> str:
    """A6-10: what a typed Value cell does: "apply" now, "pend" for Apply Variant / Set Only, or "refuse"."""
    if refused:
        return "refuse"
    if not pending:
        return "none"
    return "apply" if auto_rebuild else "pend"


def _model_text(row) -> str:
    """BUG-2478: a row's model_value as the table shows a value (canonical unit for a continuous one)."""
    value = row.get("model_value")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    unit = canonical_unit(row) if str(row.get("type", "continuous")) == "continuous" else ""
    return ("%g %s" % (value, unit)).strip()


def pending_note(row) -> str:
    """BUG-2478: the Error-column note of a parameter set but not regenerated, "" for one in step with the model."""
    if not row.get("regenerate_pending"):
        return ""
    return tr("regenerate pending: model built with {value}").format(value=_model_text(row))


def pending_banner(rows) -> str:
    """BUG-2478: the dock's one line over the table, "" when every parameter is in step with the model."""
    count = sum(1 for row in rows if row.get("regenerate_pending"))
    return tr("{count} parameter(s) changed since the last regenerate").format(count=count) if count else ""


def revert_request(rows):
    """BUG-2478: ``(operation, params)`` putting each set parameter back to the value the model is built with, as
    ONE command (one undo step), or None. A formula-driven one follows what it reads and is not sent.

    One parameter is PARAM.SET (no rebuild: the model already holds the value). Several are one PARAM.REGENERATE
    with those values: CAD.BATCH does not admit PARAM.SET, and this design point is the one the model was built
    with, so its rebuild reproduces the model.
    """
    values = {row["export_name"]: value_payload(row, row["model_value"]) for row in rows
              if row.get("regenerate_pending") and not row.get("formula") and "model_value" in row}
    if not values:
        return None
    if len(values) == 1:
        (name, value), = values.items()
        return "PARAM.SET", {"parameter": name, "value": value}
    return "PARAM.REGENERATE", {"values": values}


def _show_regenerate_pending(dock, rows):  # pragma: no cover - requires a GUI session
    text = pending_banner(rows)
    dock._foamcad_stale_text.setText(text)
    dock._foamcad_revert_button.setEnabled(revert_request(rows) is not None)
    dock._foamcad_stale_box.setVisible(bool(text))


def regenerate_now():  # pragma: no cover - requires a GUI session
    """BUG-2478: PARAM.REGENERATE with the parameters' current values (and any typed ones), as Apply Variant."""
    pending = _take_pending()
    return _run_design_point({name: typed[0] for name, typed in pending.items()}, tell=_tell_inline)


def revert_to_model():  # pragma: no cover - requires a GUI session
    """BUG-2478: every changed parameter back to the value the model is built with, in one undo step."""
    request = revert_request(parameter_rows())
    if request is None:
        refresh()
        return None
    operation, params = request

    def done(result):
        refresh()
        if result is not None and not result.succeeded and not result.needs_review:
            _tell_inline(tr("Revert refused"), result.message or tr("see the report view"), icon="critical")
        else:
            _tell_inline(tr("Reverted to the model's values"), outcome_text(result))

    return call(invoke, operation, done, **params)


def _name_edited(dock, item):  # pragma: no cover - requires a GUI session
    """BUG-2331: a Parameter cell typed in place is PARAM.RENAME; an unchanged or empty one is put back."""
    row = _row_at(dock._foamcad_table, item.row())
    if row is None:
        return
    payload = rename_payload(row, item.text())
    if payload is None:
        table = dock._foamcad_table
        table.blockSignals(True)
        item.setText(str(row.get("display_name", "")))
        table.blockSignals(False)
        return

    def done(result):
        refresh()
        _status(tr("Rename %s -> %s: %s") % (row.get("display_name", ""), payload["new_name"], outcome_text(result)))

    call(invoke, "PARAM.RENAME", done, **payload)


def rename_parameter():  # pragma: no cover - requires a GUI session
    """Rename Parameter: open the selected (else first) parameter's name for typing in place."""
    dock = show_parameters_panel()
    table = dock._foamcad_table
    if table.rowCount() == 0:
        _status(tr("no parameter to rename: register one first") if FoamApp.ActiveDocument is not None
                else tr("no active document"))
        return dock
    index = table.currentRow() if table.currentRow() >= 0 else 0
    dock.raise_()
    table.setCurrentCell(index, _NAME_COLUMN)
    table.setFocus()
    table.editItem(table.item(index, _NAME_COLUMN))
    return dock


def _build_batch_group(body, layout, dock):  # pragma: no cover - requires a GUI session
    """BUG-2329: the batch box -- one parameter per line -- and Register All, hidden until asked for."""
    _, QtGui = _qt()
    group = QtGui.QGroupBox(tr("Register several"), body)
    group.setObjectName("FoamCADParamBatch")
    box = QtGui.QVBoxLayout(group)
    text = QtGui.QPlainTextEdit(group)
    text.setObjectName("FoamCADParamBatchText")
    text.setPlaceholderText(tr("One per line:\nwidth = 40 mm\nheight = 25 mm\ndepth = 2*width + 10 mm [length]"))
    box.addWidget(text)
    row = QtGui.QHBoxLayout()
    register = QtGui.QPushButton(tr("Register All"), group)
    register.setObjectName("FoamCADParamBatchRegister")
    register.setToolTip(tr("Register every line in one undo step; one refused line registers none "
                        "(PARAM.REGISTER.BATCH)"))
    register.clicked.connect(lambda *_: register_batch_text())
    close = QtGui.QPushButton(tr("Close"), group)
    close.clicked.connect(lambda *_: group.setVisible(False))
    QtCore, _ = _qt()

    class _EscapeCloses(QtCore.QObject):
        """D-B058-7: Esc in the box closes the group, as Close does and as Esc closes the Register form."""

        def eventFilter(self, watched, event):  # noqa: N802 - Qt API
            if event.type() == QtCore.QEvent.KeyPress and event.key() == QtCore.Qt.Key_Escape:
                group.setVisible(False)
                return True
            return False

    text._foamcad_escape = _EscapeCloses(text)
    text.installEventFilter(text._foamcad_escape)
    row.addStretch(1)
    row.addWidget(register)
    row.addWidget(close)
    box.addLayout(row)
    group.setVisible(False)
    layout.addWidget(group)
    dock._foamcad_batch = group
    dock._foamcad_batch_text = text


def register_batch():  # pragma: no cover - requires a GUI session
    """Register Several: show the batch box in the panel, ready to type into."""
    dock = show_parameters_panel()
    dock.raise_()
    dock._foamcad_batch.setVisible(True)
    dock._foamcad_batch_text.setFocus()
    return dock


def register_batch_text(text=None):  # pragma: no cover - requires a GUI session
    """PARAM.REGISTER.BATCH for the batch box's lines (or *text*); the box empties once they are in."""
    dock = _find_dock(_DOCK_NAME)
    if dock is None:
        return None
    text = dock._foamcad_batch_text.toPlainText() if text is None else text
    try:
        entries = batch_entries(text)
    except ValueError as exc:
        _status(tr("Register several: %s") % kernel_words(exc))
        return None

    def done(result):
        landed = result is not None and (result.succeeded or result.needs_review)
        if landed:
            dock._foamcad_batch_text.clear()
        refresh()
        if landed:
            _status(tr("Registered %d parameter(s): %s") % (len(entries), outcome_text(result)))
        else:  # BUG-2978: say nothing was registered, and why (a bare number needs its unit: width = 40 mm)
            text = outcome_text(result)
            if "bare number" in text:
                text += tr("; type each value with its unit, e.g. width = 40 mm")
            _status(tr("No parameter registered: %s") % text)

    return call(invoke, "PARAM.REGISTER.BATCH", done, parameters=entries)


# ----------------------------------------------------------- sliders (PLAN-028 PS-1)

#: The Sliders view: only the ranged parameters, compactly.
_SLIDER_COLUMNS = ("Parameter", "Unit", "Slider", "Value")
_SLIDERS_VALUE = _SLIDER_COLUMNS.index("Value")


def _build_slider_bar(body, layout, dock):  # pragma: no cover - requires a GUI session
    """The Sliders view toggle, Preview all, its step count and frame capture."""
    _, QtGui = _qt()
    bar = QtGui.QHBoxLayout()
    view = QtGui.QCheckBox(tr("Sliders view"), body)
    view.setObjectName("FoamCADParamSlidersView")
    view.setToolTip(tr("Show only the parameters with a range, each with its slider"))
    view.toggled.connect(lambda *_: refresh())
    bar.addWidget(view)
    bar.addStretch(1)
    every = QtGui.QPushButton(tr("Preview all"), body)
    every.setObjectName("FoamCADParamRangePreviewAll")
    every.setIcon(body.style().standardIcon(QtGui.QStyle.SP_MediaPlay))
    every.setToolTip(tr("Range preview of every ranged parameter in turn: Minimum to Maximum, then back to the "
                        "start values; the model and the undo stack do not change (Esc stops)"))
    every.clicked.connect(lambda *_: range_preview_all())
    bar.addWidget(every)
    steps = QtGui.QSpinBox(body)
    steps.setObjectName("FoamCADParamRangePreviewSteps")
    steps.setRange(1, 200)
    steps.setValue(PREVIEW_STEPS)
    steps.setPrefix(tr("steps: "))
    steps.setToolTip(tr("How many steps a range preview takes from Minimum to Maximum"))
    bar.addWidget(steps)
    capture = QtGui.QCheckBox(tr("Save frames"), body)
    capture.setObjectName("FoamCADParamRangePreviewCapture")
    capture.setToolTip(tr("Save each range preview frame as a PNG image of the 3D view"))
    bar.addWidget(capture)
    layout.addLayout(bar)
    dock._foamcad_sliders_view = view
    dock._foamcad_preview_steps = steps
    dock._foamcad_preview_capture = capture


def _render_sliders(dock, rows):  # pragma: no cover - requires a GUI session
    """Slider cells into the visible view: the Slider column of the table, or the compact Sliders view."""
    QtCore, QtGui = _qt()
    table, compact = dock._foamcad_table, dock._foamcad_sliders
    only = dock._foamcad_sliders_view.isChecked()
    table.setVisible(not only)
    compact.setVisible(only)
    owner = _SliderOwner(dock)
    # F-12-9: the cells are made anew; the control the arrow keys go to keeps them
    focused = dock.window().focusWidget()
    focused = focused.objectName() if focused is not None and dock.isAncestorOf(focused) else ""
    if focused.startswith("FoamCADParamSlider_") and focused.endswith("_control"):
        QtCore.QTimer.singleShot(0, lambda: _focus_slider(dock, focused))
    if not only:
        compact.setRowCount(0)
        for index, row in enumerate(rows):
            if control_for(row)[0] != _NO_SLIDER:
                table.setCellWidget(index, _SLIDER_COLUMN, _sliders.SliderCell(row, table, owner).widget)
            else:
                table.removeCellWidget(index, _SLIDER_COLUMN)
        return
    for index in range(table.rowCount()):
        table.removeCellWidget(index, _SLIDER_COLUMN)
    shown = ranged(rows)
    compact.setRowCount(len(shown))
    pending = dock._foamcad_pending
    for index, row in enumerate(shown):
        typed = pending.get(row.get("export_name", ""))
        for column, text in enumerate((row.get("display_name", ""), canonical_unit(row), "",
                                       typed[1] if typed is not None else row.get("value", ""))):
            item = QtGui.QTableWidgetItem(str(text))
            item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
            if column == 0:
                item.setData(QtCore.Qt.UserRole, row.get("export_name", ""))
            compact.setItem(index, column, item)
        compact.setCellWidget(index, 2, _sliders.SliderCell(row, compact, owner).widget)
    compact.resizeColumnsToContents()


def _focus_slider(dock, name):  # pragma: no cover - requires a GUI session
    _, QtGui = _qt()
    compact = dock._foamcad_sliders_view.isChecked()
    table = dock._foamcad_sliders if compact else dock._foamcad_table
    for row in range(table.rowCount()):  # not findChildren: the replaced cells live on until Qt deletes them
        cell = table.cellWidget(row, 2 if compact else _SLIDER_COLUMN)
        control = cell.findChild(QtGui.QWidget, name) if cell is not None else None
        if control is not None:
            control.setFocus()


def _value_item(dock, export):  # pragma: no cover - requires a GUI session
    """The value cell of `export` in the visible view, with its table (the cell is None if it is not shown)."""
    QtCore, _ = _qt()
    if dock._foamcad_sliders_view.isChecked():
        table, key, column = dock._foamcad_sliders, 0, _SLIDERS_VALUE
    else:
        table, key, column = dock._foamcad_table, _EXPORT_COLUMN, _VALUE_COLUMN
    for index in range(table.rowCount()):
        item = table.item(index, key)
        if item is None:
            continue
        name = item.data(QtCore.Qt.UserRole) if key == 0 else item.text()
        if name == export:
            return table, table.item(index, column)
    return table, None


class _SliderOwner:  # pragma: no cover - requires a GUI session
    """The panel side of `param_sliders.SliderCell`: value-cell colour, commit, status."""

    def __init__(self, dock):
        self.dock = dock

    def mark(self, export, text, state, reason):
        """`state`: "pending" (yellow until the model answers), "refused" (red, with the reason) or "ok"."""
        _, QtGui = _qt()
        table, item = _value_item(self.dock, export)
        if item is None:
            return
        table.blockSignals(True)
        item.setText(text)
        item.setBackground(QtGui.QBrush(QtGui.QColor(_sliders.YELLOW)) if state == "pending" else QtGui.QBrush())
        if state == "refused":
            item.setForeground(QtGui.QBrush(QtGui.QColor(_sliders.RED)))
            item.setToolTip(tr("refused: {refusal}").format(refusal=reason))
        else:
            item.setForeground(QtGui.QBrush())
        table.blockSignals(False)
        if state == "refused":
            _status(tr("{name}: refused: {refusal}").format(name=export, refusal=reason))

    def commit(self, row, payload, text, then):
        """A released value: one PARAM.REGENERATE (one undo step), or, with Rebuild on Enter unticked, the
        pending design point (Apply Variant / Discard), as a typed value is."""
        export = row.get("export_name", "")
        if self.dock._foamcad_auto_rebuild.isChecked():
            call(invoke, "PARAM.REGENERATE", then, values={export: payload})
            return
        from foamcad.facade.envelope import CommandResult, LifecycleState  # noqa: PLC0415
        self.dock._foamcad_pending_doc = FoamApp.ActiveDocument
        self.dock._foamcad_pending[export] = (payload, text)
        then(CommandResult(status=LifecycleState.PLANNED, command_id="PARAM.REGENERATE",
                           message=tr("pending: Apply Variant or Discard")))

    def after_commit(self, export, text, reason):
        refresh()
        if reason:
            self.mark(export, text, "refused", reason)

    def status(self, text):
        _status(text)

    def range_preview(self, rows):
        return _range_preview(self.dock, rows)


def _range_preview(dock, rows):  # pragma: no cover - requires a GUI session
    capture = None
    if dock._foamcad_preview_capture.isChecked():
        import os
        import time as _time
        stamp = _time.strftime("%Y%m%d-%H%M%S")  # i18n-ok: a folder name
        capture = os.path.join(FoamApp.getUserAppDataDir(), "RangePreview", stamp)  # i18n-ok: a folder name
        os.makedirs(capture, exist_ok=True)
        _status(tr("Range preview frames go to {path}").format(path=capture))
    run = _sliders.RangePreview(rows, dock._foamcad_preview_steps.value(), _SliderOwner(dock), capture)
    dock._foamcad_range_preview = run
    return run.start()


def range_preview_all():  # pragma: no cover - requires a GUI session
    """Preview all: every ranged parameter, Minimum to Maximum in N steps, then back to the start values."""
    dock = show_parameters_panel()
    return _range_preview(dock, ranged(parameter_rows()))


def _range_edited(dock, item, row):  # pragma: no cover - requires a GUI session
    """A Min / Max cell typed in place: PARAM.REPLACE with the bound (empty removes it); the slider follows."""
    QtCore, _ = _qt()
    key = "minimum" if item.column() == _MIN_COLUMN else "maximum"
    text = item.text().strip()
    old = row.get(key)
    if text == ("" if old is None else str(old)):
        return
    try:
        bound = cell_value(row, text)[0] if text else None
    except ValueError as exc:
        _status("%s: %s" % (row.get("display_name", ""), exc))
        QtCore.QTimer.singleShot(0, refresh)
        return
    name = row.get("export_name", "")

    def done(result):
        refresh()
        if result is not None and not result.succeeded and not result.needs_review:
            _tell_inline(tr("Range not changed"), result.message or tr("see the report view"), icon="critical")
        else:
            _status(tr("PARAM.REPLACE %s: %s") % (name, outcome_text(result)))

    # Queued: the refresh in `done` must not delete this item inside its own itemChanged signal.
    QtCore.QTimer.singleShot(0, lambda: call(invoke, "PARAM.REPLACE", done, **{"parameter": name, key: bound}))


def _show_pending(rows=None):  # pragma: no cover - requires a GUI session
    """§3.8's disclosure for the typed values, shown above the decision."""
    dock = _find_dock(_DOCK_NAME)
    if dock is None:
        return
    pending = dock._foamcad_pending
    dock._foamcad_pending_box.setVisible(bool(pending))
    if not pending:
        return
    lines = change_disclosure(
        rows if rows is not None else parameter_rows(),
        {name: typed[1] for name, typed in pending.items()},
    )
    lines.append("")
    lines.append(tr(
        "Apply Variant rebuilds the document in one transaction as a new, "
        "reversible revision, measured before and after. Set Only changes the "
        "parameter set and re-evaluates its formulas; the document is NOT "
        "rebuilt until a variant is applied."
    ))
    dock._foamcad_disclosure.setText(
        tr("This modifies the model. It will change:\n{items}").format(items="\n".join(lines))
    )


def _take_pending():  # pragma: no cover - requires a GUI session
    dock = _find_dock(_DOCK_NAME)
    if dock is None:
        return {}
    _drop_foreign_pending(dock)
    pending = dict(dock._foamcad_pending)
    dock._foamcad_pending.clear()
    return pending


def apply_variant():  # pragma: no cover - requires a GUI session
    """PARAM.REGENERATE (§14.3) for the typed values, reported in the panel."""
    pending = _take_pending()
    if not pending:
        return None
    return _run_design_point(
        {name: typed[0] for name, typed in pending.items()}, tell=_tell_inline
    )


def set_only():  # pragma: no cover - requires a GUI session
    """PARAM.SET (§14.3 step 2) for each typed value; no rebuild."""
    pending = _take_pending()
    lines = []
    names = sorted(pending)
    last = [None]

    def finish():
        refresh()
        if lines:
            lines.append(tr("The document is not rebuilt until a variant is applied."))
            _tell_inline(tr("Parameter set"), "\n".join(lines))

    def step(index):
        # One PARAM.SET at a time: each is a whole-document write, so they run in order, and the next
        # one is submitted only when this one has been adopted (or refused).
        if index >= len(names):
            finish()
            return

        def done(result):
            last[0] = result
            lines.append("%s: %s" % (names[index], outcome_text(result)))
            if result is not None and not result.succeeded and not result.needs_review:
                lines.append(tr("  refused: %s") % (result.message or tr("see the report view")))
                finish()
                return
            step(index + 1)

        call(invoke, "PARAM.SET", done, parameter=names[index], value=pending[names[index]][0])

    step(0)
    return last[0]


def discard_pending():  # pragma: no cover - requires a GUI session
    _take_pending()
    refresh()


def edit_values():  # pragma: no cover - requires a GUI session
    """Set Value / Generate Variant: open the panel on the selected parameter's value, else the first editable one."""
    dock = show_parameters_panel()
    table = dock._foamcad_table
    selected = table.currentRow()
    row = _row_at(table, selected) if selected >= 0 else None
    if row is not None and not editability(row)[0]:
        dock.raise_()
        _status(tr("{parameter} is calculated by the formula {formula}. Change the formula instead.").format(
            parameter=row.get("display_name", ""), formula=row.get("formula", "")))
        return dock
    for index in (selected,) if row is not None else range(table.rowCount()):
        row = _row_at(table, index)
        if row is not None and editability(row)[0]:
            dock.raise_()
            _status(tr("Type the new value of {parameter}").format(parameter=row.get("display_name", "")))
            table.setCurrentCell(index, _VALUE_COLUMN)
            table.setFocus()
            table.editItem(table.item(index, _VALUE_COLUMN))
            return dock
    _status(
        tr("no editable parameter: register one, or change the formula that "
        "drives it (§14.1)") if FoamApp.ActiveDocument is not None
        else tr("no active document")
    )
    return dock


def _tell_inline(title, text, detail="", icon="information"):  # pragma: no cover
    """The panel's result line, in place of a modal box (TI-F-018)."""
    try:
        from .statusbar import user_error, user_message, user_warning  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from statusbar import user_error, user_message, user_warning  # noqa: PLC0415
    {"critical": user_error, "warning": user_warning}.get(icon, user_message)(
        "%s: %s" % (title, text.splitlines()[0] if text else ""))
    dock = _find_dock(_DOCK_NAME)
    if dock is not None:
        dock._foamcad_status.setText(
            "%s: %s%s" % (title, text, "\n" + detail if detail else ""))


def _status(text):  # pragma: no cover - requires a GUI session
    dock = _find_dock(_DOCK_NAME)
    if dock is not None:
        dock._foamcad_status.setText(text)
    FoamApp.Console.PrintMessage("[FoamCAD] %s\n" % (text,))


# ------------------------------------------------------- dialog plumbing


def _dialog(title):  # pragma: no cover - requires a GUI session
    _, QtGui = _qt()
    dialog = QtGui.QDialog(_window())
    dialog.setWindowTitle(title)
    layout = QtGui.QVBoxLayout(dialog)
    form = QtGui.QFormLayout()
    layout.addLayout(form)
    return dialog, layout, form


def _disclose(dialog, layout, text):  # pragma: no cover - requires a GUI session
    _, QtGui = _qt()
    label = QtGui.QLabel(text, dialog)
    label.setWordWrap(True)
    layout.addWidget(label)
    return label


def _ok_cancel(dialog, layout, ok_text="OK"):  # pragma: no cover
    _, QtGui = _qt()
    box = QtGui.QDialogButtonBox(
        QtGui.QDialogButtonBox.Ok | QtGui.QDialogButtonBox.Cancel, dialog
    )
    box.button(QtGui.QDialogButtonBox.Ok).setText(ok_text)
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    layout.addWidget(box)
    return box


def _spin(parent, value=0.0):  # pragma: no cover - requires a GUI session
    _, QtGui = _qt()
    spin = number_spin_box(parent)
    # Wide range, six decimals: §6.3 wants exact entry, and a spin box that
    # clamps or rounds is not exact.
    spin.setDecimals(6)
    spin.setRange(-1.0e9, 1.0e9)
    spin.setValue(float(value))
    return spin


#: D-B058-3: what an inline form's apply returns while its command runs; the form stays until the result says
#: whether it closes (committed) or shows the refusal beside it.
PENDING = object()


def show_inline(dialog, apply):  # pragma: no cover - requires a GUI session
    """A6-12: show a built form in the Parameters panel instead of running it as a modal dialog.

    The form's OK calls ``apply()``: a returned string is a refusal shown under the form, which stays
    open; None closes it. Cancel and Esc close it. Opening another form closes this one.
    """
    QtCore, QtGui = _qt()
    dock = show_parameters_panel()
    host = dock._foamcad_inline_host
    close_inline(dock)
    dialog.setParent(host, QtCore.Qt.Widget)
    title = QtGui.QLabel("<b>%s</b>" % dialog.windowTitle(), dialog)
    dialog.layout().insertWidget(0, title)
    # PLAN-024 W3-H: the form scrolls inside the panel (its Advanced rows were squeezed to no height), and
    # ui_state(panel=FORM_NAME) reads its fields with their facade keys from the scroll area
    scroll = QtGui.QScrollArea(host)
    scroll.setObjectName(FORM_NAME)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QtGui.QFrame.NoFrame)
    scroll.setWidget(dialog)
    # BUG-2734 (lane E2): the panel's other rows squeezed the scroll area to ~64 px (live, W6/E2/live/probe2):
    # below the name every row, Group among them, lay outside it and a click there reached no field
    scroll.setMinimumHeight(min(dialog.sizeHint().height(), FORM_MIN_HEIGHT))
    scroll._foamcad_fields = getattr(dialog, "_foamcad_fields", None) or {}
    scroll._foamcad_card = dialog
    dialog._foamcad_scroll = scroll
    # D9: a click on the form's empty area takes the focus, so the next Esc reaches the form
    dialog.setFocusPolicy(QtCore.Qt.ClickFocus)
    host.layout().insertWidget(0, scroll)
    dock._foamcad_inline_error.setText("")
    box = dialog.findChild(QtGui.QDialogButtonBox)
    ok_button = box.button(QtGui.QDialogButtonBox.Ok) if box is not None else None

    def run():
        try:
            refusal = apply()
        except ValueError as exc:
            refusal = kernel_words(exc)
        if refusal is PENDING:
            return
        if refusal:
            refuse(refusal)
        elif dock._foamcad_inline is dialog:
            close_inline(dock)

    def ok(*_):
        commit = getattr(dialog, "_foamcad_commit", None)
        return commit(run) if commit is not None else run()

    def refuse(text):
        set_invalid = getattr(dialog, "_foamcad_set_invalid", None)
        if set_invalid is not None:
            set_invalid(text)  # D9: the reason beside the form; Done waits for a changed value
        else:
            dock._foamcad_inline_error.setText(text)

    if box is not None:
        box.accepted.disconnect()
        box.accepted.connect(ok)
        box.rejected.disconnect()
        box.rejected.connect(lambda *_: dialog.reject())
    dialog.rejected.connect(lambda *_: close_inline(dock) if dock._foamcad_inline is dialog else None)
    dock._foamcad_inline = dialog
    dock._foamcad_inline_refuse = refuse
    _adopt(dialog, dock._foamcad_inline_error, ok_button)
    host.setVisible(True)
    dialog.show()
    dock.raise_()
    dialog.setFocus()
    return dialog


#: PLAN-024 W3-H: the objectName of the form shown in the Parameters panel (Register, Bind, Configurations...).
FORM_NAME = "FoamCADParamForm"
#: The least height the form keeps in the Parameters panel (a longer form scrolls inside it).
FORM_MIN_HEIGHT = 320


def _adopt(dialog, status, ok_button):  # pragma: no cover - requires a GUI session
    """D9 for an inline form through the shared card surface (``assembly_card_host.adopt``): Enter / Done commit
    once, a click on empty canvas commits at the form's values, one Esc closes it with no undo step, a refused
    key or value is explained beside the form. Without the host the form keeps Enter, Done and Esc."""
    try:
        try:
            from . import assembly_card_host  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            import assembly_card_host  # type: ignore[no-redef]  # noqa: PLC0415
        assembly_card_host.adopt(dialog, status, ok_button)
    except Exception as exc:  # noqa: BLE001 - the form still works with Enter, Done and Esc
        FoamApp.Console.PrintWarning("[FoamCAD] Parameters form: D9 surface not attached: %s\n" % (exc,))


def close_inline(dock=None):  # pragma: no cover - requires a GUI session
    dock = dock if dock is not None else _find_dock(_DOCK_NAME)
    form = getattr(dock, "_foamcad_inline", None) if dock is not None else None
    if dock is None or form is None:
        return
    dock._foamcad_inline = None
    try:
        form.done(0)  # finished: the card surface lets go of the canvas and hands the keyboard back
        form.hide()
        scroll = getattr(form, "_foamcad_scroll", None)
        (scroll if scroll is not None else form).deleteLater()
    except RuntimeError:  # already deleted
        pass
    dock._foamcad_inline_error.setText("")
    dock._foamcad_inline_host.setVisible(False)


def _tell(title, text, detail="", icon="information"):  # pragma: no cover
    _, QtGui = _qt()
    box = QtGui.QMessageBox(_window())
    box.setIcon(
        {
            "information": QtGui.QMessageBox.Information,
            "warning": QtGui.QMessageBox.Warning,
            "critical": QtGui.QMessageBox.Critical,
        }[icon]
    )
    box.setWindowTitle(title)
    box.setText(text)
    if detail:
        box.setInformativeText(detail)
    box.exec()


def _choose_parameter(rows, title):  # pragma: no cover - requires a GUI session
    _, QtGui = _qt()
    labels = [
        "%s (%s)" % (row.get("display_name", ""), row.get("export_name", ""))
        for row in rows
    ]
    from .options_host import document_left  # noqa: PLC0415

    before = FoamApp.ActiveDocument  # BUG-5047
    chosen, accepted = QtGui.QInputDialog.getItem(
        _window(), title, tr("Parameter:"), labels, 0, False
    )
    if not accepted or document_left(before):
        return None
    return rows[labels.index(chosen)]


# --------------------------------------------------------- PARAM.REGISTER


def build_register_dialog():  # pragma: no cover - requires a GUI session
    """Assemble the Register dialog. Returns (dialog, read).

    Built separately from being shown, here and for the two dialogs below, so a
    live-Qt check can construct one and inspect its fields without entering a
    modal loop (`Test/param_gui_family_evidence.py`). A dialog nobody can drive is a
    dialog nobody can hold to §3.8.
    """
    _, QtGui = _qt()
    dialog, layout, form = _dialog(tr("Register parameter"))

    name = QtGui.QLineEdit(dialog)
    form.addRow(tr("Display name"), name)
    description = QtGui.QLineEdit(dialog)
    form.addRow(tr("Description"), description)
    group = QtGui.QLineEdit(dialog)  # BUG-2734
    group.setPlaceholderText(tr("empty: no group (e.g. a part name)"))
    form.addRow(tr("Group"), group)

    kind = _choice_combo(dialog)
    kind.addItems(list(_TYPES))
    form.addRow(tr("Type"), kind)

    dimension = _choice_combo(dialog)
    dimension.addItems(list(_DIMENSIONS))
    dimension.setCurrentIndex(_DIMENSIONS.index("length"))
    form.addRow(tr("Dimension"), dimension)

    value = _spin(dialog, 0.0)
    form.addRow(tr("Value"), value)
    unit = QtGui.QComboBox(dialog)
    form.addRow(tr("Unit"), unit)

    text_value = QtGui.QLineEdit(dialog)
    text_value.setPlaceholderText(tr("value for a boolean (true/false) or category"))
    form.addRow(tr("Value (non-numeric)"), text_value)

    choices = QtGui.QLineEdit(dialog)
    choices.setPlaceholderText(tr("comma-separated, required for discrete/categorical"))
    form.addRow(tr("Choices"), choices)

    use_minimum = QtGui.QCheckBox(tr("Minimum"), dialog)
    minimum = _spin(dialog, 0.0)
    form.addRow(use_minimum, minimum)
    use_maximum = QtGui.QCheckBox(tr("Maximum"), dialog)
    maximum = _spin(dialog, 0.0)
    form.addRow(use_maximum, maximum)

    formula = QtGui.QLineEdit(dialog)
    formula.setPlaceholderText(tr("e.g. 2*width + 10 mm — units and dimensions are checked"))
    form.addRow(tr("Expression"), formula)
    formula_error = QtGui.QLabel("", dialog)
    formula_error.setWordWrap(True)
    formula_error.setStyleSheet("color: #c0392b")
    formula_error.setObjectName("FoamCADParamRegister_formula_error")
    form.addRow("", formula_error)

    constraints = QtGui.QPlainTextEdit(dialog)
    constraints.setPlaceholderText(tr("one expression per line, e.g. length > width"))
    constraints.setMaximumHeight(70)
    form.addRow(tr("Constraints"), constraints)
    constraint_error = QtGui.QLabel("", dialog)
    constraint_error.setWordWrap(True)
    constraint_error.setStyleSheet("color: #c0392b")
    constraint_error.setObjectName("FoamCADParamRegister_constraint_error")
    form.addRow("", constraint_error)

    topology = QtGui.QCheckBox(tr("may change topology"), dialog)
    form.addRow("", topology)
    remesh = QtGui.QCheckBox(tr("requires remeshing downstream"), dialog)
    remesh.setChecked(True)
    form.addRow("", remesh)
    invalidates = QtGui.QCheckBox(tr("may invalidate names"), dialog)
    form.addRow("", invalidates)

    # PLAN-024 W3-H (BUG-2758/2973): `impact`, the §14.5 declaration of what a change of this parameter
    # invalidates. All on is the Facade's default (§3.14); clearing one is sent as the impact mapping.
    impact_box = QtGui.QGroupBox(tr("Impact: a change invalidates"), dialog)
    impact_box.setObjectName("FoamCADParamRegister_impact")
    impact_grid = QtGui.QGridLayout(impact_box)
    impact = {}
    for index, (key, label) in enumerate(IMPACT_FLAGS):
        check = QtGui.QCheckBox(tr(label), impact_box)
        check.setChecked(True)
        check.setObjectName("FoamCADParamRegister_impact_" + key)
        impact_grid.addWidget(check, index // 2, index % 2)
        impact[key] = check
    form.addRow(impact_box)

    def retune():
        offered = units_for({"dimension": str(dimension.currentText())})
        unit.clear()
        unit.addItems(list(offered))
        numeric = str(kind.currentText()) not in ("boolean", "categorical")
        value.setEnabled(numeric)
        unit.setEnabled(numeric)
        text_value.setEnabled(not numeric)
        choices.setEnabled(
            str(kind.currentText()) in ("discrete", "categorical")
        )

    dimension.currentIndexChanged.connect(lambda *_: retune())
    kind.currentIndexChanged.connect(lambda *_: retune())
    retune()

    # R1-C7 / R1-m68: the quick form is Name, Dimension, Value, Unit; everything
    # else sits behind "Show advanced options" (a global variable is two clicks).
    advanced_rows = [description, group, kind, text_value, choices, minimum, maximum,
                     formula, formula_error, constraints, constraint_error,
                     topology, remesh, invalidates, impact_box]
    advanced = QtGui.QCheckBox(tr("Show advanced options"), dialog)
    advanced.setObjectName("FoamCADParamRegister_advanced")
    form.insertRow(0, advanced)

    def reveal(on):
        for widget in advanced_rows:
            form.setRowVisible(widget, bool(on))

    advanced.toggled.connect(reveal)
    reveal(False)

    # Wave rule (BUG-2739 lesson): the collapsed group says when it holds a value that is not the default.
    def defaults_now():
        return (description.text(), group.text(), kind.currentIndex(), text_value.text(), choices.text(),
                use_minimum.isChecked(), use_maximum.isChecked(), formula.text(), constraints.toPlainText(),
                topology.isChecked(), remesh.isChecked(), invalidates.isChecked(),
                tuple(c.isChecked() for c in impact.values()))

    initial = defaults_now()

    def mark(*_):
        changed = defaults_now() != initial
        advanced.setText(tr("Show advanced options (changed)") if changed else tr("Show advanced options"))
        advanced.setProperty("foamcadChanged", bool(changed))

    for signal in (description.textChanged, group.textChanged, kind.currentIndexChanged, text_value.textChanged,
                   choices.textChanged, use_minimum.toggled, use_maximum.toggled, formula.textChanged,
                   constraints.textChanged, topology.toggled, remesh.toggled, invalidates.toggled,
                   *(c.toggled for c in impact.values())):
        signal.connect(mark)

    _disclose(
        dialog,
        layout,
        tr("The formula and the constraints are sent as written and evaluated "
        "behind the Facade — this panel never evaluates an expression (§3.5). "
        "Impact (advanced) starts with everything ticked, which is what §3.14 "
        "assumes for an undeclared change: invalidating too much costs time, too "
        "little costs correctness."),
    )
    box = _ok_cancel(dialog, layout, tr("Register"))
    rows_now = parameter_rows() if FoamApp.ActiveDocument is not None else []

    def recheck():
        from foamcad.semantic import NameTriple  # noqa: PLC0415
        own = NameTriple.from_display(name.text().strip()).export_name if name.text().strip() else ""
        problem = check_formula(formula.text(), str(dimension.currentText()), rows_now, own)
        formula_error.setText(problem)
        # BUG-601: the constraint lines are dimension-checked as they are typed;
        # this parameter's own name is known to them too.
        extra = [{"export_name": own, "dimension": str(dimension.currentText())}] if own else []
        bad = check_constraints(constraints.toPlainText(), list(rows_now) + extra)
        constraint_error.setText(bad)
        box.button(QtGui.QDialogButtonBox.Ok).setEnabled(not problem and not bad)

    formula.textChanged.connect(lambda *_: recheck())
    name.textChanged.connect(lambda *_: recheck())
    dimension.currentIndexChanged.connect(lambda *_: recheck())
    constraints.textChanged.connect(lambda *_: recheck())

    def read():
        chosen_kind = str(kind.currentText())
        chosen_unit = str(unit.currentText())
        params = {
            "name": name.text().strip(),
            "type": chosen_kind,
            "dimension": str(dimension.currentText()),
            "may_change_topology": bool(topology.isChecked()),
            "requires_remeshing": bool(remesh.isChecked()),
            "may_invalidate_names": bool(invalidates.isChecked()),
        }
        if description.text().strip():
            params["description"] = description.text().strip()
        if group.text().strip():
            params["group"] = group.text().strip()

        if chosen_kind == "boolean":
            params["value"] = text_value.text().strip().lower() in ("1", "true", "yes")
        elif chosen_kind == "categorical":
            params["value"] = text_value.text().strip()
        elif chosen_kind == "integer":
            params["value"] = int(value.value())
        else:
            params["value"] = value_payload(
                {"type": chosen_kind}, value.value(), chosen_unit
            )
            params["unit"] = chosen_unit

        entries = [c.strip() for c in choices.text().split(",") if c.strip()]
        if entries:
            params["choices"] = tuple(entries)
        if use_minimum.isChecked():
            params["minimum"] = value_payload(
                {"type": "continuous"}, minimum.value(), chosen_unit
            )
        if use_maximum.isChecked():
            params["maximum"] = value_payload(
                {"type": "continuous"}, maximum.value(), chosen_unit
            )
        if formula.text().strip():
            params["formula"] = formula.text().strip()
        lines = [
            line.strip()
            for line in constraints.toPlainText().splitlines()
            if line.strip()
        ]
        if lines:
            params["constraints"] = tuple(lines)
        declared = impact_payload({key: check.isChecked() for key, check in impact.items()})
        if declared is not None:
            params["impact"] = declared
        return params

    # Named handles rather than positional `findChildren` lookups. A spin box
    # owns an internal line edit, so "the first QLineEdit" is an answer that
    # changes when a field is added above it.
    dialog._foamcad_fields = {
        "name": name,
        "description": description,
        "group": group,
        "type": kind,
        "dimension": dimension,
        "value": value,
        "unit": unit,
        "text_value": text_value,
        "choices": choices,
        "formula": formula,
        "formula_error": formula_error,
        "ok": box.button(QtGui.QDialogButtonBox.Ok),
        "constraints": constraints,
        "constraint_error": constraint_error,
        "may_change_topology": topology,
        "advanced": advanced,
        "minimum": minimum,
        "maximum": maximum,
        "may_invalidate_names": invalidates,
        "requires_remeshing": remesh,
        "impact": impact_box,
    }
    for key, check in impact.items():
        dialog._foamcad_fields["impact." + key] = check
    return dialog, read


def register_parameter(then=None):  # pragma: no cover - requires a GUI session
    """PARAM.REGISTER (§14.2): declare a parameter and its metadata, in the panel (A6-12).

    *then* runs after a successful register (Bind with no parameter continues into the bind form)."""
    if FoamApp.ActiveDocument is None:
        _status(tr("Register parameter: no active document"))
        return None

    dialog, read = build_register_dialog()

    def apply():
        params = read()
        label = params["name"]
        if not label:
            return tr("A parameter needs a name.")

        def done(result):
            refresh()
            if result is not None and not result.succeeded and not result.needs_review:
                _tell_inline(tr("Parameter not registered"), result.message or tr("see the report view"))
                return
            _status(tr("PARAM.REGISTER %s: %s") % (label, outcome_text(result)))
            for warning in getattr(result, "warnings", ()) or ():
                _tell_inline(tr("Registered, with a warning"), warning)
            if then is not None:
                then()

        call(invoke, "PARAM.REGISTER", done, **params)
        return None

    return show_inline(dialog, apply)


# ----------------------------------------- PARAM.REPLACE / PARAM.UNREGISTER
# ISSUE-31: a registered parameter could not be corrected or removed.


def _selected_or_chosen(title):  # pragma: no cover - requires a GUI session
    """The row selected in the table, else the only one; else None with a prompt to select one (A6-12)."""
    if FoamApp.ActiveDocument is None:
        _status(tr("%s: no active document") % title)
        return None
    rows = parameter_rows()
    if not rows:
        _status(tr("%s: no parameters are registered in this document; register one first") % title)
        return None
    dock = show_parameters_panel()
    table = dock._foamcad_table
    if table.currentRow() >= 0:
        row = _row_at(table, table.currentRow())
        if row is not None:
            return row
    if len(rows) == 1:
        return rows[0]
    dock.raise_()
    table.setFocus()
    # D-B059-7: said in the status bar as well; the panel's own line can be out of view
    _tell_inline(title, tr("select the parameter's row in the table, then run it again"))
    return None


def build_replace_dialog(row):  # pragma: no cover - requires a GUI session
    """Formula, default, range, choices, constraints and description of `row`,
    editable: everything PARAM.REPLACE takes but the value (set in the table).
    Returns (dialog, read)."""
    _, QtGui = _qt()
    dialog, layout, form = _dialog(tr("Edit parameter %s") % row.get("display_name", ""))
    unit = canonical_unit(row)
    formula = QtGui.QLineEdit(str(row.get("formula", "") or ""), dialog)
    formula.setPlaceholderText(tr("empty: a free value, set in the table"))
    bounds = {}
    for key in ("minimum", "maximum"):
        value = row.get(key)
        field = QtGui.QLineEdit("" if value is None else str(value), dialog)
        field.setPlaceholderText(tr("empty: unbounded{unit}").format(unit=" (%s)" % unit if unit else ""))
        bounds[key] = field
    description = QtGui.QLineEdit(str(row.get("description", "") or ""), dialog)
    group = QtGui.QLineEdit(str(row.get("group", "") or ""), dialog)  # BUG-2734
    group.setPlaceholderText(tr("empty: no group"))
    old_default = row.get("default")
    default = QtGui.QLineEdit("" if old_default is None else str(old_default), dialog)
    default.setPlaceholderText(tr("value Reset returns to{unit}").format(unit=" (%s)" % unit if unit else ""))
    old_choices = ", ".join(str(c) for c in (row.get("choices") or ()))
    choices = QtGui.QLineEdit(old_choices, dialog)
    choices.setPlaceholderText(tr("comma-separated, for discrete/categorical"))
    choices.setEnabled(str(row.get("type", "")) in ("discrete", "categorical"))
    old_constraints = "\n".join(str(c) for c in (row.get("constraints") or ()))
    constraints = QtGui.QPlainTextEdit(old_constraints, dialog)
    constraints.setPlaceholderText(tr("one expression per line, e.g. length > width"))
    constraints.setMaximumHeight(70)
    old_dimension = str(row.get("dimension", "") or "scalar") or "scalar"
    dimension = _choice_combo(dialog)
    dimension.addItems(list(_DIMENSIONS))
    if old_dimension in _DIMENSIONS:
        dimension.setCurrentIndex(_DIMENSIONS.index(old_dimension))
    form.addRow(tr("Dimension:"), dimension)  # BUG-602: a legacy scalar can become a length
    form.addRow(tr("Expression:"), formula)
    formula_error = QtGui.QLabel("", dialog)
    formula_error.setWordWrap(True)
    formula_error.setStyleSheet("color: #c0392b")
    form.addRow("", formula_error)
    form.addRow(tr("Default:"), default)
    form.addRow(tr("Minimum:"), bounds["minimum"])
    form.addRow(tr("Maximum:"), bounds["maximum"])
    form.addRow(tr("Choices:"), choices)
    form.addRow(tr("Constraints:"), constraints)
    constraint_error = QtGui.QLabel("", dialog)
    constraint_error.setWordWrap(True)
    constraint_error.setStyleSheet("color: #c0392b")
    form.addRow("", constraint_error)
    form.addRow(tr("Description:"), description)
    form.addRow(tr("Group:"), group)
    _disclose(dialog, layout, tr("Keeps the parameter's name and binding. Apply a "
              "variant afterwards to rebuild the model with it (PARAM.REPLACE)."))
    box = _ok_cancel(dialog, layout)
    rows_now = parameter_rows() if FoamApp.ActiveDocument is not None else []

    def recheck():
        chosen = str(dimension.currentText())
        problem = check_formula(formula.text(), chosen, rows_now, row.get("export_name", ""))
        formula_error.setText(problem)
        others = [dict(r, dimension=chosen) if r.get("export_name") == row.get("export_name") else r
                  for r in rows_now]
        bad = check_constraints(constraints.toPlainText(), others)
        constraint_error.setText(bad)
        box.button(QtGui.QDialogButtonBox.Ok).setEnabled(not problem and not bad)

    formula.textChanged.connect(lambda *_: recheck())
    dimension.currentIndexChanged.connect(lambda *_: recheck())
    constraints.textChanged.connect(lambda *_: recheck())
    recheck()
    dialog._foamcad_fields = {"formula_error": formula_error, "dimension": dimension,
                              "constraint_error": constraint_error,
                              "ok": box.button(QtGui.QDialogButtonBox.Ok),
                              "formula": formula, "default": default,
                              "minimum": bounds["minimum"], "maximum": bounds["maximum"],
                              "choices": choices, "constraints": constraints,
                              "description": description, "group": group}
    for key, widget in dialog._foamcad_fields.items():
        widget.setObjectName("FoamCADParamReplace_" + key)

    def read():
        params = {"parameter": row.get("export_name", "")}
        if str(dimension.currentText()) != old_dimension:
            params["dimension"] = str(dimension.currentText())
        if formula.text().strip() != str(row.get("formula", "") or ""):
            params["formula"] = formula.text().strip()
        entries = tuple(c.strip() for c in choices.text().split(",") if c.strip())
        if choices.text().strip() != old_choices:
            params["choices"] = entries
        lines = tuple(line.strip() for line in constraints.toPlainText().splitlines()
                      if line.strip())
        if "\n".join(lines) != old_constraints:
            params["constraints"] = lines
        # a new default may be a new choice; BUG-4753: the units are those of the dimension chosen here
        typed = dict(row, choices=entries, dimension=str(dimension.currentText()))
        text = default.text().strip()
        if text != ("" if old_default is None else str(old_default)):
            params["default"] = cell_value(typed, text)[0] if text else None
        for key, field in bounds.items():
            text = field.text().strip()
            old = row.get(key)
            if text == ("" if old is None else str(old)):
                continue
            params[key] = cell_value(typed, text)[0] if text else None
        if description.text() != str(row.get("description", "") or ""):
            params["description"] = description.text()
        if group.text().strip() != str(row.get("group", "") or ""):
            params["group"] = group.text().strip()
        return params

    return dialog, read


def replace_parameter():  # pragma: no cover - requires a GUI session
    """PARAM.REPLACE: change a parameter's formula, range or description."""
    row = _selected_or_chosen(tr("Edit parameter"))
    if row is None:
        return None
    dialog, read = build_replace_dialog(row)

    def apply():
        params = read()  # a ValueError is shown under the form, which stays open
        if len(params) == 1:
            _status(tr("PARAM.REPLACE: nothing changed"))
            return None

        def done(result):
            refresh()
            if result is not None and not result.succeeded and not result.needs_review:
                _tell_inline(tr("Parameter not changed"), result.message or tr("see the report view"))
            else:
                _status(tr("PARAM.REPLACE %s: %s") % (params["parameter"], outcome_text(result)))

        call(invoke, "PARAM.REPLACE", done, **params)
        return None

    return show_inline(dialog, apply)


def build_unregister_form(row):  # pragma: no cover - requires a GUI session
    """The Unregister confirmation as a panel form (A6-12): what goes, what stays, Remove / Cancel."""
    dialog, layout, form = _dialog(tr("Unregister parameter"))
    _disclose(dialog, layout, tr("Remove %s and its binding? The value it drove stays in the model.")
              % row.get("display_name", ""))
    bindings = [b for b in (row.get("binding"), *(row.get("extra_bindings") or ()))
                if b and b.get("kind", "none") != "none"]
    if bindings:  # PLAN-038: PARAM.UNBIND, also for a binding whose object was deleted
        _, QtGui = _qt()
        what = dialog._foamcad_what = QtGui.QComboBox(dialog)
        what.setObjectName("FoamCADParamUnregister_what")
        what.addItem(tr("The parameter and its bindings"), None)
        for b in bindings:
            what.addItem(tr("Only the binding to {target}").format(target="%s.%s" % (b["object_name"], b["target"])),
                         (b["object_name"], b["target"]))
        form.addRow(tr("Remove"), what)
    _ok_cancel(dialog, layout, tr("Remove"))
    dialog._foamcad_keeps_verb = True  # D-B059-6: the removal is named on its button
    return dialog


def unregister_parameter():  # pragma: no cover - requires a GUI session
    """PARAM.UNREGISTER: remove a parameter and its binding."""
    row = _selected_or_chosen(tr("Unregister parameter"))
    if row is None:
        return None

    def apply():
        def done(result):
            refresh()
            if result is not None and not result.succeeded and not result.needs_review:
                _tell_inline(tr("Parameter not removed"), result.message or tr("see the report view"))
            else:
                _status(tr("PARAM.UNREGISTER %s: %s") % (row.get("export_name", ""), outcome_text(result)))

        what = getattr(form, "_foamcad_what", None)
        binding = what.currentData() if what is not None else None
        if binding:
            def unbound(result):
                refresh()
                _status(tr("PARAM.UNBIND %s: %s") % (row.get("export_name", ""), outcome_text(result)))

            call(invoke, "PARAM.UNBIND", unbound, parameter=row.get("export_name", ""), object=binding[0],
                 target=binding[1])
            return None
        call(invoke, "PARAM.UNREGISTER", done, parameter=row.get("export_name", ""))
        return None

    form = build_unregister_form(row)
    return show_inline(form, apply)


# ------------------------------------------------------------ PARAM.BIND.*
#
# §14.1's four binding sources and §14.4's fifth, behind one dialog. They share
# an implementation because they share a guarantee: `_verify_binding` refuses a
# target that is not there at *bind* time, and this dialog is where that refusal
# has to be visible. A binding that names a property which does not exist is a
# study that dies at design point 1 of 200, hours after someone set it up -- and
# a refusal printed into a console nobody is watching costs those hours anyway.

#: kind -> (operation_id, target parameter name, target label).
_BINDINGS = {  # i18n-ok: operation ids; the label is shown through tr()
    "property": ("PARAM.BIND.PROPERTY", "property", "Property"),
    "sketch": ("PARAM.BIND.SKETCH", "constraint", "Named constraint"),
    "spreadsheet": ("PARAM.BIND.SPREADSHEET", "alias", "Alias"),
    "direct_edit": ("PARAM.BIND.DIRECT_EDIT", "property", "Property"),
}

#: §14.4, verbatim in intent. Shown before the bind, not after: a user who
#: believes they have recovered the designer's intent will trust the parameter
#: further than it can carry, and telling them once it is bound is late.
_DIRECT_EDIT_DISCLOSURE = (
    "This creates a FoamCAD parameter wrapped around a direct edit — "  # D-B058-5: no section number
    "not recovered CAD intent. STEP and STL do not normally carry the original "
    "design feature tree, so this drives the direct-edit record FoamCAD added "
    "on top of the imported model. It cannot know what the original designer "
    "meant by the face it moves.\n\n"
    "Check each value it drives in the view: it is meant for use at the "
    "screen, not for an unattended sweep."
)


def _document_objects():  # pragma: no cover - requires a GUI session
    """The document's objects a parameter can drive: FoamCAD's hidden carriers are left out (BUG-2974). D-B058-4:
    the model's objects come first, the scene, lights and grid after them (the Object list opened on Scene)."""
    from foamcad.scene.model import is_scene_object  # noqa: PLC0415

    doc = FoamApp.ActiveDocument
    found = [obj for obj in doc.Objects if obj.Name not in INTERNAL_OBJECTS] if doc is not None else []
    return sorted(found, key=is_scene_object)


def _sheet_aliases(obj):
    """The aliases a spreadsheet defines, sorted (BUG-2974: the Alias combo offers them)."""
    get_alias = getattr(obj, "getAlias", None)
    cells = getattr(obj, "getUsedCells", None) or getattr(obj, "getNonEmptyCells", None)
    if get_alias is None or cells is None:
        return []
    found = set()
    for cell in cells() or ():
        try:
            alias = get_alias(cell)
        except Exception:  # noqa: BLE001 - a cell the sheet cannot name has no alias
            alias = None
        if alias:
            found.add(str(alias))
    return sorted(found)


#: Property types a numeric parameter can drive (TI-F-014: links, strings and
#: placement are internal plumbing, not dimensions).
_BINDABLE_PROPERTY_TYPES = (
    "App::PropertyDistance", "App::PropertyLength", "App::PropertyAngle",
    "App::PropertyFloat", "App::PropertyInteger", "App::PropertyQuantity",
    "App::PropertyPercent",
)


def _targets_for(kind, obj):
    """What the selected object offers as a binding target.

    Presentation only: the list is read off the document object, which is
    interaction, not business logic. Whether a target is *acceptable* stays
    `_verify_binding`'s decision -- this only spares the user the typo, and
    the combo stays editable so the refusal path is still reachable.

    Only numeric properties are offered, and a direct edit's own dimension
    (`Distance`) comes first: the combo pre-selects its first entry, which
    used to be `Base` -- so Promote bound the link, not the value (TI-F-003).
    """
    if obj is None:
        return []
    if kind in ("property", "direct_edit"):
        names = sorted(getattr(obj, "PropertiesList", ()) or ())
        type_of = getattr(obj, "getTypeIdOfProperty", None)
        if type_of is not None:
            names = [
                n for n in names
                if str(type_of(n)).startswith(_BINDABLE_PROPERTY_TYPES)
            ]
        if "Distance" in names:
            names.remove("Distance")
            names.insert(0, "Distance")  # i18n-ok: a property name
        # BUG-037: a placement's coordinates are dimensions a study sweeps
        # (PARAM.BIND.PROPERTY writes through the dotted path). The rotation
        # angle is written in radians from the degree parameter (BUG-059).
        if (kind == "property" and type_of is not None
                and "Placement" in (getattr(obj, "PropertiesList", ()) or ())
                and str(type_of("Placement")) == "App::PropertyPlacement"):
            names += ["Placement.Base.x", "Placement.Base.y", "Placement.Base.z",
                      "Placement.Rotation.Angle"]
        # BUG-2284: a spline / loft section is parametric through its stored points.
        if kind == "property" and type_of is not None and "Points" in (getattr(obj, "PropertiesList", ()) or ())                 and str(type_of("Points")) == "App::PropertyVectorList":
            from foamcad.param.handlers import indexed_targets  # noqa: PLC0415

            names += indexed_targets("Points", len(obj.Points))
        return names
    if kind == "sketch":
        constraints = getattr(obj, "Constraints", None) or []
        return sorted(c.Name for c in constraints if getattr(c, "Name", ""))
    if kind == "spreadsheet":
        return _sheet_aliases(obj)
    return []


def object_label(name, label) -> str:
    """A6-11: an object as the user named it, ``Wing (Box001)``; the internal name alone when they agree."""
    label = str(label or "").strip()
    return name if not label or label == name else "%s (%s)" % (label, name)


def build_bind_dialog(kind, row, objects, rows=None):  # pragma: no cover - needs a GUI
    """Assemble the Bind dialog for `kind`. Returns (dialog, read).

    `read()` gives (object_name, target); ``dialog._foamcad_params()`` the whole PARAM.BIND.* request
    (parameter, object, target key, replace). PLAN-024 W3-H (BUG-2974): the parameter is a field of the form
    (``rows``: every registered parameter, ``row`` preselected), so two parameters and no selected row no
    longer end in a status line; ``replace`` is a field; the object defaults to the selection, else to the
    first object of the kind that offers a target. The target combo is editable on
    purpose: pre-filling it from the object spares the user the typo, but a
    combo that could only offer existing targets would make the certified
    bind-time refusal unreachable from the GUI, and an unreachable refusal is
    one nobody notices has stopped working.
    """
    _, QtGui = _qt()
    target_label = tr(_BINDINGS[kind][2])

    dialog, layout, form = _dialog(
        tr("Bind a parameter to %s") % inline(_BINDINGS[kind][2])
    )

    rows = list(rows) if rows else [row]
    parameter = QtGui.QComboBox(dialog)
    parameter.addItems([str(r.get("display_name") or r.get("export_name", "")) for r in rows])
    exports = [str(r.get("export_name", "")) for r in rows]
    if row is not None and row.get("export_name") in exports:
        parameter.setCurrentIndex(exports.index(row.get("export_name")))
    form.addRow(tr("Parameter"), parameter)

    combo = QtGui.QComboBox(dialog)
    # A6-11: the user's names, with the internal name only where it differs.
    combo.addItems([object_label(obj.Name, getattr(obj, "Label", "")) for obj in objects])
    selection = FoamGui.Selection.getSelection()
    names = [obj.Name for obj in objects]
    combo.setCurrentIndex(bind_default(
        kind, [(obj.Name, getattr(obj, "TypeId", ""), bool(_targets_for(kind, obj))) for obj in objects],
        selection[0].Name if selection else ""))
    form.addRow(tr("Object"), combo)

    target = QtGui.QComboBox(dialog)
    target.setEditable(True)
    form.addRow(target_label, target)

    replace = QtGui.QCheckBox(tr("Replace the parameter's current binding"), dialog)
    replace.setToolTip(tr("Off: a parameter that is already bound is refused, naming its binding."))
    form.addRow("", replace)

    kindness = QtGui.QLabel("", dialog)
    kindness.setWordWrap(True)
    form.addRow("", kindness)

    def retarget():
        obj = objects[combo.currentIndex()]
        current = target.currentText()
        targets = list(_targets_for(kind, obj))
        target.clear()
        target.addItems(targets)
        if current in targets:  # D-B058-2: a name the new object does not carry is not kept (Done refused it)
            target.setCurrentIndex(targets.index(current))
        if kind == "direct_edit":
            from foamcad.direct import is_direct_edit  # noqa: PLC0415

            kindness.setText(
                tr("%s is a Direct Edit Stack node.") % obj.Name
                if is_direct_edit(obj)
                else tr("%s is not a Direct Edit Stack node. This binding "  # D-B058-5: no section number
                "drives a direct edit's own dimension; the operation decides "
                "whether this target exists.") % obj.Name
            )
        elif kind == "sketch" and getattr(obj, "Constraints", None) is None:
            kindness.setText(
                tr("%s is not a sketch. Only named constraints can be driven: a "
                "constraint's index moves when the sketch is edited.") % obj.Name
            )
        else:
            kindness.setText("")

    combo.currentIndexChanged.connect(lambda *_: retarget())
    retarget()

    # A6-11: a dimension clicked in the view (a sketch constraint in sketch edit, or a feature's
    # dimension) fills Object and target; the button re-reads the pick after the form opened.
    def from_pick(report=True):
        for ref in _picked_refs():
            try:
                found = bind_target_from_pick(kind, ref, FoamApp.ActiveDocument.getObject)
            except ValueError as exc:
                kindness.setText(kernel_words(exc))
                return
            if found is not None and found[0] in names:
                combo.setCurrentIndex(names.index(found[0]))
                target.setEditText(found[1])
                return
        if report:
            kindness.setText(tr("Click a dimension in the view first (a named sketch constraint, "
                             "or a feature such as a Pull), then press Use picked dimension."))

    if kind in ("property", "sketch", "direct_edit"):
        use_pick = QtGui.QPushButton(tr("Use picked dimension"), dialog)
        use_pick.setObjectName("FoamCADBindFromPick")
        use_pick.clicked.connect(lambda *_: from_pick())
        form.addRow("", use_pick)
        from_pick(report=False)

    if kind == "direct_edit":
        _disclose(dialog, layout, tr(_DIRECT_EDIT_DISCLOSURE))
    elif kind == "spreadsheet":
        _disclose(
            dialog,
            layout,
            tr("The alias is checked against the sheet now, not at the first "
            "design point."),
        )
    else:
        _disclose(
            dialog,
            layout,
            tr("The target is checked now, not at the first design point: a "
            "binding that names something which is not there would otherwise "
            "fail hours into a sweep."),
        )
    _ok_cancel(dialog, layout, tr("Bind"))

    target_key = _BINDINGS[kind][1]
    dialog._foamcad_fields = {"parameter": parameter, "object": combo, "target": target,
                              target_key: target, "replace": replace, "note": kindness}

    def read():
        return objects[combo.currentIndex()].Name, str(target.currentText()).strip()

    def params():
        object_name, chosen = read()
        out = {"parameter": exports[parameter.currentIndex()] if exports else "", "object": object_name,
               target_key: chosen}
        if replace.isChecked():
            out["replace"] = True
        return out

    dialog._foamcad_params = params
    return dialog, read


def _picked_refs():  # pragma: no cover - requires a GUI session
    """The view/tree pick as refs: `Obj.Sub` per sub-element, `Obj` for a whole object."""
    return ["%s.%s" % (pick.ObjectName, sub) if sub else pick.ObjectName
            for pick in FoamGui.Selection.getSelectionEx()
            for sub in (pick.SubElementNames or ("",))]


def bind_target_from_pick(kind, ref, get_object):
    """A6-11: (object, target) a dimension pick binds, or None when the pick is no dimension.

    Resolved by `pick_list.dimension_target`: a sketch constraint binds by its name (an index moves when the
    sketch is edited, so an unnamed constraint is refused); a feature dimension binds as a property.
    """
    try:
        from .pick_list import DIMENSION_PROPERTIES, dimension_target  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from pick_list import DIMENSION_PROPERTIES, dimension_target  # type: ignore  # noqa: PLC0415
    ref = str(ref)
    if "." not in ref:   # a feature picked whole: its first dimension property
        obj = get_object(ref)
        prop = next((p for p in DIMENSION_PROPERTIES if obj is not None and hasattr(obj, p)), None)
        ref = "%s.%s" % (ref, prop) if prop else ref
    found = dimension_target(ref)
    if found is None:
        return None
    name, what, which = found
    name = name.rpartition(".")[2] or name
    if what == "constraint":
        if kind != "sketch":
            return None
        obj = get_object(name)
        constraints = list(getattr(obj, "Constraints", None) or ())
        if not 0 <= which < len(constraints):
            return None
        label = str(getattr(constraints[which], "Name", "") or "")
        if not label:
            raise ValueError(tr("Constraint%d of %s has no name. Name it in the sketch first: an unnamed "
                             "constraint's index moves when the sketch is edited.") % (which + 1, name))
        return name, label
    return (name, which) if kind in ("property", "direct_edit") else None


def _bind(kind):  # pragma: no cover - requires a GUI session
    operation_id, target_param, _label = _BINDINGS[kind]
    target_label = tr(_BINDINGS[kind][2])

    if FoamApp.ActiveDocument is not None and not parameter_rows():
        # TI-F-010: nothing to bind yet -- register one here rather than
        # dead-ending on "register one first". BUG-353: a cancelled Register
        # just closes; a successful one continues into the bind form (A6-12).
        return register_parameter(then=lambda: _bind(kind) if parameter_rows() else None)
    if FoamApp.ActiveDocument is None:
        _status(tr("Bind parameter: no active document"))
        return None
    rows = parameter_rows()
    # A6-11: the row selected in the panel is preselected; BUG-2974: with none, the form's Parameter field
    # asks (the first row is offered) rather than the bind ending in a status line.
    dock = show_parameters_panel()
    table = dock._foamcad_table
    row = _row_at(table, table.currentRow()) if table.currentRow() >= 0 else None
    row = row if row is not None else rows[0]

    objects = _document_objects()
    if not objects:
        _status(tr("Bind parameter: the document has no objects to bind to"))
        return None

    dialog, read = build_bind_dialog(kind, row, objects, rows)

    def apply():
        params = dialog._foamcad_params()
        if not params.get(target_param):
            return tr("Name the %s to drive.") % inline(_BINDINGS[kind][2])
        if not params.get("parameter"):
            return tr("Choose the parameter to bind.")

        def done(result):
            refresh()
            _report_bind(kind, operation_id, result)
            dock = _find_dock(_DOCK_NAME)
            if dock is None or getattr(dock, "_foamcad_inline", None) is not dialog:
                return
            if result is not None and not result.succeeded and not result.needs_review:
                dock._foamcad_inline_refuse(result.message or tr("see the report view"))  # D-B058-3: form stays
            else:
                close_inline(dock)

        call(invoke, operation_id, done, **params)
        return PENDING

    return show_inline(dialog, apply)


def _report_bind(kind, operation_id, result):  # pragma: no cover
    """Put a bind-time refusal in front of the user, not in the report view.

    The refusal is the certified behaviour of this family
    (corpus/param/*/\\*_refused_at_bind), and its whole value is arriving
    *now*. A study binds once and sweeps for hours; a refusal the user does not
    see until the sweep dies has cost exactly what checking at bind time was
    meant to save. So it is modal.
    """
    if result is None:
        _tell(tr("Binding refused"), tr("No active document."), icon="critical")
        return

    if not result.succeeded and not result.needs_review:
        _tell(
            tr("Binding refused"),
            result.message or tr("see the report view"),
            tr("Refused now, at bind time, rather than at the first design point. "
            "Nothing was bound and the model is untouched."),
            icon="critical",
        )
        return

    _status("%s: %s" % (operation_id, outcome_text(result)))
    warnings = list(getattr(result, "warnings", ()) or ())
    if kind == "direct_edit":
        # §14.4's warning is shown whether or not the handler emitted one: the
        # claim being guarded against is what the user now believes they have,
        # and that does not depend on the handler's warning list.
        _tell_inline(
            tr("Bound — read this"),
            tr(_DIRECT_EDIT_DISCLOSURE),
            "\n\n".join(warnings),
            icon="warning",
        )
    elif warnings:
        _tell_inline(tr("Bound, with warnings"), "\n\n".join(warnings), icon="warning")


def bind_property():  # pragma: no cover
    return _bind("property")


def bind_sketch():  # pragma: no cover
    return _bind("sketch")


def bind_spreadsheet():  # pragma: no cover
    return _bind("spreadsheet")


def bind_direct_edit():  # pragma: no cover
    return _bind("direct_edit")


# ------------------------------------------------------- PARAM.REGENERATE


def _run_design_point(design_point, tell=None):  # pragma: no cover - GUI
    """Apply a confirmed design point, bracketed by the §3.8 measurement.

    `tell` reports the outcome; the panel passes `_tell_inline`.
    """
    tell = tell or _tell
    # The two PARAM.COMPARE reads bracket the rebuild. 2D.2: none of the three is instant, so each runs on the
    # scheduler and the next starts from the previous one's `then`.
    def measured(first):
        before = artifact_payload(first, "geometry_snapshot")

        def report(result):
            _report_design_point(before, result, tell)

        call(invoke, "PARAM.REGENERATE", report, values=design_point)

    return invoke("PARAM.COMPARE", then=measured)


def _report_design_point(before, result, tell):  # pragma: no cover - GUI
    refresh()

    detail = []
    point = artifact_payload(result, "design_point")
    if point:
        detail.append(tr("touched: %s") % ", ".join(point.get("objects_touched", [])))
        if point.get("topology_movers"):
            detail.append(
                tr("topology movers: %s") % ", ".join(point["topology_movers"])
            )
        detail.append(tr("remesh required: %s") % point.get("remesh_required"))
    for warning in getattr(result, "warnings", ()) or ():
        detail.append(tr("warning: %s") % warning)

    if before is None:
        _tell_design_point(result, detail, tell)
        return

    def compared(measured):   # 2D.2: once the after-measurement ended
        after = artifact_payload(measured, "geometry_comparison")
        if after is not None:
            detail.append("")
            detail.append(tr("before/after (§3.8):"))
            detail.extend("  " + line for line in comparison_lines(after))
        _tell_design_point(result, detail, tell)

    invoke("PARAM.COMPARE", baseline=before, then=compared)


def _tell_design_point(result, detail, tell):  # pragma: no cover - GUI
    if result is not None and not result.succeeded and not result.needs_review:
        tell(
            "Design point rejected",
            result.message or "see the report view",
            "\n".join(detail),
            icon="critical",
        )
    else:
        tell(
            "Variant generated",
            outcome_text(result),
            "\n".join(detail),
            icon="warning" if getattr(result, "needs_review", False) else "information",
        )


# ---------------------------------------------------------- PARAM.COMPARE


def compare():  # pragma: no cover - requires a GUI session
    """PARAM.COMPARE (§5.5 "Compare Revisions"): measure, or measure against.

    The handler is stateless by design -- the matrix row says baselines are the
    caller's to keep -- so the baseline lives in this module and the dialog
    says plainly whether one is held.
    """
    _, QtGui = _qt()
    if FoamApp.ActiveDocument is None:
        _tell(tr("Compare"), tr("No active document."), icon="warning")
        return None

    held = _BASELINE[0] if _BASELINE_DOC[0] is FoamApp.ActiveDocument else None
    dialog, layout, _form = _dialog(tr("Compare revisions"))
    _disclose(
        dialog,
        layout,
        tr("Baseline held: revision %s") % held["revision"]
        if held
        else tr("No baseline is held yet. Capture one, change the model, then "
        "compare."),
    )
    box = QtGui.QDialogButtonBox(dialog)
    capture = box.addButton(tr("Capture baseline"), QtGui.QDialogButtonBox.AcceptRole)
    against = box.addButton(tr("Compare with baseline"), QtGui.QDialogButtonBox.ActionRole)
    box.addButton(QtGui.QDialogButtonBox.Close)
    against.setEnabled(held is not None)
    layout.addWidget(box)

    outcome = [None]

    def do_capture():
        capture.setEnabled(False)
        against.setEnabled(False)
        invoke("PARAM.COMPARE", then=captured)   # 2D.2: the dialog stays open until it ended

    def captured(result):
        payload = artifact_payload(result, "geometry_snapshot")
        if payload is None:
            _tell(tr("Compare"), tr("The measurement did not return a snapshot."),
                  icon="critical")
        else:
            _BASELINE[0] = payload
            _BASELINE_DOC[0] = FoamApp.ActiveDocument
            _status(
                tr("baseline captured at revision %s (%d object(s))")
                % (payload.get("revision", ""), len(payload.get("objects", {})))
            )
            outcome[0] = payload
        dialog.accept()

    def do_compare():
        capture.setEnabled(False)
        against.setEnabled(False)
        invoke("PARAM.COMPARE", baseline=_BASELINE[0], then=compared)   # 2D.2: the dialog stays open until it ended

    def compared(result):
        dialog.accept()  # D-B059-4: closed before the result's message opens, not under it
        payload = artifact_payload(result, "geometry_comparison")
        if payload is None:
            _tell(tr("Compare"), tr("The comparison did not return a result."),
                  icon="critical")
        else:
            outcome[0] = payload
            _tell(
                tr("Comparison"),
                "%s -> %s%s"
                % (
                    payload.get("baseline_revision", ""),
                    payload.get("current_revision", ""),
                    tr("  (topology changed)") if payload.get("topology_changed") else "",
                ),
                "\n".join(comparison_lines(payload)),
            )

    capture.clicked.connect(do_capture)
    against.clicked.connect(do_compare)
    box.rejected.connect(dialog.reject)
    dialog.exec()
    return outcome[0]


# --------------------------------------------------- PARAM.STUDY_CONTRACT


def study_contract():  # pragma: no cover - requires a GUI session
    """PARAM.STUDY_CONTRACT (Gate G): the contract FoamStudy consumes."""
    if FoamApp.ActiveDocument is None:
        _tell(tr("Study contract"), tr("No active document."), icon="warning")
        return None

    try:
        from .options_host import file_dialog  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import file_dialog  # type: ignore[no-redef]  # noqa: PLC0415
    directory = file_dialog("folder", _window(), tr("Write study-contract.json to (Cancel to only inspect it)"),
                            key="study")
    params = {"output_dir": str(directory)} if directory else {}
    result = invoke("PARAM.STUDY_CONTRACT", **params)

    payload = artifact_payload(result, "study_contract")
    if payload is None:
        _tell(
            tr("Study contract"),
            result.message if result is not None else tr("no active document"),
            icon="critical",
        )
        return result

    detail = [
        tr("%d parameter(s)") % len(payload.get("parameters", [])),
        tr("evaluation order: %s") % ", ".join(payload.get("evaluation_order", [])),
        tr("revision: %s") % payload.get("revision", ""),
    ]
    path = None
    for artifact in getattr(result, "artifacts", ()) or ():
        if getattr(artifact, "kind", "") == "study_contract":
            path = getattr(artifact, "path", None)
    detail.append(
        tr("written to %s") % path if path else tr("not written to disk (inspect only)")
    )
    _tell(tr("Study contract"), outcome_text(result), "\n".join(detail))
    _status(tr("PARAM.STUDY_CONTRACT: %s") % detail[0])
    return result


# ------------------------------------------- part configurations (PM-5)


def _build_config_group(body, layout, dock):  # pragma: no cover - requires a GUI session
    """The Configurations section: a list, its buttons, and one table of
    values / suppression / properties with a column per configuration."""
    QtCore, QtGui = _qt()
    group = QtGui.QGroupBox(tr("Configurations"), body)
    group.setObjectName("FoamCADParamConfigs")
    box = QtGui.QVBoxLayout(group)
    names = QtGui.QListWidget(group)
    names.setObjectName("FoamCADParamConfig_list")
    names.setMaximumHeight(90)
    names.setToolTip(tr("Double-click a configuration to activate it"))
    names.itemDoubleClicked.connect(lambda item: config_activate(item.data(QtCore.Qt.UserRole)))
    box.addWidget(names)
    row = QtGui.QHBoxLayout()
    for label, slot, tip in (
        ("Activate", lambda: config_activate(),
         "Switch the model to the selected configuration (PARAM.CONFIG.ACTIVATE)"),
        ("Add...", lambda: config_add(),
         "Name the current values as a new configuration (PARAM.CONFIG.ADD)"),
        ("Duplicate", lambda: config_add(duplicate=True),
         "Copy the selected configuration (PARAM.CONFIG.ADD from_config)"),
        ("Edit...", lambda: config_edit(),
         "Rename; part number, description, material (PARAM.CONFIG.UPDATE)"),
        ("Delete", lambda: config_delete(), "Forget the selected configuration (PARAM.CONFIG.DELETE)"),
        ("Import...", lambda: config_import_table(),
         "Design table: one CSV row per configuration (PARAM.CONFIG.FROM_TABLE)"),
    ):
        button = QtGui.QPushButton(tr(label), group)
        button.setObjectName("FoamCADParamConfig_" + label.strip(".").lower())
        button.setToolTip(tr(tip))
        button.clicked.connect(lambda *_, call=slot: call())
        row.addWidget(button)
    box.addLayout(row)
    matrix = QtGui.QTableWidget(0, 0, group)
    matrix.setObjectName("FoamCADParamConfig_table")
    matrix.setMinimumHeight(140)
    matrix.itemChanged.connect(_config_cell_edited)
    box.addWidget(matrix)
    note = QtGui.QLabel(group)
    tool_guidance.set_note(
        note, tr("Each column is a configuration; edit a cell to change it."),
        tr("Each column is a configuration. Edit a value, tick a suppression box or type a property "
        "to change that configuration only; editing the active one rebuilds the model."))
    note.setWordWrap(True)
    box.addWidget(note)
    layout.addWidget(group)
    dock._foamcad_config_list = names
    dock._foamcad_config_table = matrix
    dock._foamcad_config_model = []
    dock._foamcad_config_names = []


def refresh_configs():  # pragma: no cover - requires a GUI session
    """Re-read the configurations (a read, like `refresh`) and render the table."""
    QtCore, QtGui = _qt()
    dock = _find_dock(_DOCK_NAME)
    if dock is None or not hasattr(dock, "_foamcad_config_table"):
        return None
    names, matrix = dock._foamcad_config_list, dock._foamcad_config_table
    configs = configuration_rows() if FoamApp.ActiveDocument is not None else []
    selected = _selected_config_name()
    names.blockSignals(True)
    names.clear()
    for config in configs:
        item = QtGui.QListWidgetItem(config["name"] + (tr("  (active)") if config["active"] else ""))
        item.setData(QtCore.Qt.UserRole, config["name"])
        if config["active"]:
            font = item.font()
            font.setBold(True)
            item.setFont(font)
        names.addItem(item)
        if config["name"] == selected:
            names.setCurrentItem(item)
    names.blockSignals(False)
    model = config_matrix(parameter_rows() if FoamApp.ActiveDocument is not None else [], configs,
                          suppressible_features())
    dock._foamcad_config_model = model
    dock._foamcad_config_names = [c["name"] for c in configs]
    matrix.blockSignals(True)
    matrix.clear()
    matrix.setRowCount(len(model))
    matrix.setColumnCount(len(configs))
    matrix.setHorizontalHeaderLabels([c["name"] + (" *" if c["active"] else "") for c in configs])
    matrix.setVerticalHeaderLabels([r["label"] for r in model])
    for r, spec in enumerate(model):
        for c, config in enumerate(configs):
            value = spec["cells"][config["name"]]
            item = QtGui.QTableWidgetItem("" if spec["kind"] == "suppress" else str(value))
            flags = QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable
            if spec["kind"] == "suppress":
                item.setCheckState(QtCore.Qt.Checked if value else QtCore.Qt.Unchecked)
                flags |= QtCore.Qt.ItemIsUserCheckable
            else:
                flags |= QtCore.Qt.ItemIsEditable
            item.setFlags(flags)
            if config["active"]:
                item.setBackground(QtGui.QBrush(QtGui.QColor(60, 90, 140, 40)))
            matrix.setItem(r, c, item)
    matrix.blockSignals(False)
    matrix.resizeColumnsToContents()
    return dock


def _selected_config_name():  # pragma: no cover - requires a GUI session
    dock = _find_dock(_DOCK_NAME)
    if dock is None or not hasattr(dock, "_foamcad_config_list"):
        return ""
    QtCore, _ = _qt()
    item = dock._foamcad_config_list.currentItem()
    return item.data(QtCore.Qt.UserRole) if item is not None else ""


def _config_target(name=None, title="Configuration"):  # pragma: no cover - requires a GUI session
    """The named configuration, else the selected one, else ask."""
    if name:
        return name
    show_parameters_panel()
    name = _selected_config_name()
    if name:
        return name
    configs = configuration_rows()
    if not configs:
        _status(tr("no configurations yet: use Add to name the current values"))
        return ""
    _, QtGui = _qt()
    from .options_host import document_left  # noqa: PLC0415

    before = FoamApp.ActiveDocument  # BUG-5047
    chosen, accepted = QtGui.QInputDialog.getItem(
        _window(), title, tr("Configuration:"), [c["name"] for c in configs], 0, False)
    return chosen if accepted and not document_left(before) else ""


def _report_config(result, what):  # pragma: no cover - requires a GUI session
    refresh()
    _status("%s: %s" % (what, outcome_text(result)))
    return result


def _config_call(operation_id, what, **params):  # pragma: no cover - requires a GUI session
    """A PARAM.CONFIG.* command, reported in the panel when it has finished."""
    return call(invoke, operation_id, lambda result: _report_config(result, what), **params)


def config_activate(name=None):  # pragma: no cover - requires a GUI session
    """PARAM.CONFIG.ACTIVATE for the chosen configuration; a refusal is shown in the panel."""
    name = _config_target(name, tr("Activate Configuration"))
    if not name:
        return None
    return _config_call("PARAM.CONFIG.ACTIVATE", tr("Activate %s") % name, name=name)


def build_config_form(configs, features, param_rows, edit=None, source=""):  # pragma: no cover - needs a GUI
    """PLAN-024 W3-H (BUG-2982): the Add / Edit Configuration form with every key of PARAM.CONFIG.ADD
    (name, from_config, values, suppressed, properties) or PARAM.CONFIG.UPDATE (name, new_name, values,
    suppressed, properties). ``edit`` is the configuration's name for Edit, None for Add. Returns
    (dialog, read); read() gives the request's params or raises ValueError with the reason."""
    QtCore, QtGui = _qt()
    by_name = {c["name"]: c for c in configs}
    dialog, layout, form = _dialog(tr("Edit Configuration") if edit is not None else tr("Add Configuration"))
    fields = {}
    if edit is not None:
        which = QtGui.QComboBox(dialog)  # user names, never translated
        which.addItems(list(by_name))
        if edit in by_name:
            which.setCurrentIndex(list(by_name).index(edit))
        which.setObjectName("FoamCADParamConfigEdit_config")
        form.addRow(tr("Configuration"), which)
        fields["name"] = which
    name = QtGui.QLineEdit(dialog)
    name.setObjectName("FoamCADParamConfigEdit_name")
    form.addRow(tr("New name") if edit is not None else tr("Name"), name)
    fields["new_name" if edit is not None else "name"] = name
    origin = None
    if edit is None:
        origin = QtGui.QComboBox(dialog)
        origin.addItem(tr("(the current model)"), "")
        for config in configs:
            origin.addItem(config["name"], config["name"])
        if source in by_name:
            origin.setCurrentIndex(1 + list(by_name).index(source))
        origin.setObjectName("FoamCADParamConfigAdd_from")
        origin.setToolTip(tr("Copy values, suppression and properties from this configuration"))
        form.addRow(tr("Start from"), origin)
        fields["from_config"] = origin
        name.setText((tr("%s copy") % source) if source else tr("Config %d") % (len(configs) + 1))
        offered = [name.text()]

        def follow_source(*_):
            """D-B060-3: the offered name follows Start from ("Long copy") until a name is typed."""
            if name.text() != offered[0]:
                return
            chosen = origin.currentData() or ""
            offered[0] = (tr("%s copy") % chosen) if chosen else tr("Config %d") % (len(configs) + 1)
            name.setText(offered[0])

        origin.currentIndexChanged.connect(follow_source)
    values = QtGui.QLineEdit(dialog)
    values.setObjectName("FoamCADParamConfigEdit_values")
    settable = [r["export_name"] for r in param_rows if not r.get("formula")]
    values.setPlaceholderText(tr("e.g. %s") % ", ".join(
        "%s = %s" % (n, "10 mm") for n in settable[:2]) if settable else tr("no settable parameter"))
    values.setToolTip(tr("Values this configuration sets, as name = value; the rest keep %s") % (
        tr("the configuration's own") if edit is not None else tr("the starting values")))
    form.addRow(tr("Values"), values)
    fields["values"] = values
    suppressed = QtGui.QListWidget(dialog)
    suppressed.setObjectName("FoamCADParamConfigEdit_suppressed")
    suppressed.setMaximumHeight(90)
    names = sorted(set(features) | {n for c in configs for n in c.get("suppressed", ())})
    for feature in names:
        item = QtGui.QListWidgetItem(feature)
        item.setFlags(QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsUserCheckable)
        item.setCheckState(QtCore.Qt.Unchecked)
        suppressed.addItem(item)
    if not names:
        suppressed.addItem(tr("(no feature here supports suppression)"))
        suppressed.setEnabled(False)
    form.addRow(tr("Suppressed"), suppressed)
    fields["suppressed"] = suppressed
    props = {}
    for key, label in CONFIG_PROPERTIES:
        props[key] = QtGui.QLineEdit(dialog)
        props[key].setObjectName("FoamCADParamConfigEdit_" + key)
        form.addRow(tr(label), props[key])
        fields["properties." + key] = props[key]

    def load(*_):
        """Fill the form from the configuration it edits or starts from."""
        chosen = by_name.get(str(fields["name"].currentText())) if edit is not None else \
            by_name.get(origin.currentData() or "")
        if edit is not None and chosen is not None:
            name.setText(chosen["name"])
        ticked = set(chosen.get("suppressed", ())) if chosen else set()
        for index in range(suppressed.count() if names else 0):
            item = suppressed.item(index)
            item.setCheckState(QtCore.Qt.Checked if item.text() in ticked else QtCore.Qt.Unchecked)
        for key, widget in props.items():
            widget.setText(str(chosen.get("properties", {}).get(key, "")) if chosen else "")

    if edit is not None:
        fields["name"].currentIndexChanged.connect(load)
        load()
    else:
        origin.currentIndexChanged.connect(load)
        load()

    _ok_cancel(dialog, layout, tr("Update") if edit is not None else tr("Add"))
    dialog._foamcad_fields = fields

    def read():
        ticked = [suppressed.item(i).text() for i in range(suppressed.count() if names else 0)
                  if suppressed.item(i).checkState() == QtCore.Qt.Checked]
        properties = {k: w.text() for k, w in props.items()}
        if edit is not None:
            base = by_name.get(str(fields["name"].currentText()))
            if base is None:
                raise ValueError(tr("choose the configuration to edit"))
            return config_request(name.text(), values=values.text(), suppressed=ticked, properties=properties,
                                  param_rows=param_rows, base=base)
        source_name = origin.currentData() or ""
        start = by_name.get(source_name)
        request = config_request(name.text(), values=values.text(), suppressed=ticked, properties=properties,
                                 from_config=source_name, param_rows=param_rows)
        if start is not None:
            # A copy carries its source's suppression and properties already: send only what differs.
            request.pop("suppressed", None)
            if sorted(ticked) != sorted(start.get("suppressed", ())):
                request["suppressed"] = sorted(ticked)
            changed = {k: v.strip() for k, v in properties.items()
                       if v.strip() != str(start.get("properties", {}).get(k, ""))}
            request.pop("properties", None)
            if changed:
                request["properties"] = changed
        return request

    return dialog, read


def _config_form(edit=None, source=""):  # pragma: no cover - requires a GUI session
    """Show the Add / Edit form inline in the Parameters panel; Done sends PARAM.CONFIG.ADD / UPDATE."""
    configs = configuration_rows()
    if edit is not None and not configs:
        _status(tr("no configurations yet: use Add to name the current values"))
        return None
    dialog, read = build_config_form(configs, suppressible_features(), parameter_rows(), edit, source)
    operation = "PARAM.CONFIG.UPDATE" if edit is not None else "PARAM.CONFIG.ADD"

    def apply():
        params = read()  # a ValueError is the refusal shown beside the form
        what = (tr("Edit %s") if edit is not None else tr("Add %s")) % params.get("name", "")
        _config_call(operation, what, **params)
        return None

    return show_inline(dialog, apply)


def config_add(name=None, duplicate=False, **extra):  # pragma: no cover - requires a GUI session
    """PARAM.CONFIG.ADD: the current values under a new name, or a copy of the selected one.

    Without ``name`` the Add form opens in the panel (BUG-2982: every key of the operation is a field)."""
    show_parameters_panel()
    source = _selected_config_name() if duplicate else ""
    if duplicate and not source:
        _status(tr("select a configuration to duplicate"))
        return None
    if not name:
        return _config_form(None, source)
    params = dict(extra)
    if source:
        params["from_config"] = source
    return _config_call("PARAM.CONFIG.ADD", tr("Add %s") % name, name=name.strip(), **params)


def config_import_table(table=None):  # pragma: no cover - requires a GUI session
    """PARAM.CONFIG.FROM_TABLE: paste or load a CSV design table (a dialog unless ``table`` is given)."""
    show_parameters_panel()
    if table is None:
        QtCore, QtGui = _qt()
        dialog, layout, form = _dialog(tr("Configurations from a design table"))
        dialog.setObjectName("FoamCADParamConfigTable_dialog")
        header = ["name"] + ["%s [%s]" % (r["export_name"], r.get("unit") or "mm") if r.get("dimension") in
                             ("length", "angle", "area", "volume") else r["export_name"]  # i18n-ok: table keys
                             for r in parameter_rows()] + ["part_number", "description", "material", "suppressed"]
        edit = QtGui.QPlainTextEdit(dialog)
        edit.setObjectName("FoamCADParamConfigTable_text")
        edit.setMinimumSize(520, 200)
        edit.setPlainText(",".join(header) + "\n")
        form.addRow(edit)
        load = QtGui.QPushButton(tr("Load CSV file..."), dialog)
        load.setObjectName("FoamCADParamConfigTable_load")

        def pick():
            try:
                from .options_host import file_dialog  # noqa: PLC0415
            except ImportError:  # pragma: no cover - FoamCAD's flat module path
                from options_host import file_dialog  # type: ignore[no-redef]  # noqa: PLC0415
            path = file_dialog("open", dialog, tr("Design table"), "CSV (*.csv *.txt)", key="csv")
            if path:
                with open(path, encoding="utf-8-sig") as handle:
                    edit.setPlainText(handle.read())

        load.clicked.connect(pick)
        form.addRow(load)
        _disclose(dialog, layout, tr("First column is the configuration name; put the unit in a header "
                                  "('length [mm]') or the cell. Existing names are updated, new ones added; "
                                  "one bad row changes nothing."))
        _ok_cancel(dialog, layout, tr("Create configurations"))
        from .options_host import document_left  # noqa: PLC0415

        before = FoamApp.ActiveDocument  # BUG-5047
        if not dialog.exec() or document_left(before):
            return None
        table = edit.toPlainText()
    return _config_call("PARAM.CONFIG.FROM_TABLE", tr("Design table"), table=table)


def config_edit(name=None, new_name=None, properties=None):  # pragma: no cover - requires a GUI session
    """PARAM.CONFIG.UPDATE. Without ``new_name`` / ``properties`` the Edit form opens in the panel with every
    key of the operation (BUG-2982); the configuration is the named one, else the selected one, else the
    form's Configuration field."""
    if new_name is None and properties is None:
        show_parameters_panel()
        return _config_form(name or _selected_config_name() or "", "")
    name = _config_target(name, tr("Edit Configuration"))
    if not name:
        return None
    current = next((c for c in configuration_rows() if c["name"] == name), None)
    if current is None:
        return None
    params = {}
    if new_name and new_name != name:
        params["new_name"] = new_name
    if properties is not None:
        params["properties"] = properties
    if not params:
        return None
    return _config_call("PARAM.CONFIG.UPDATE", tr("Edit %s") % name, name=name, **params)


def config_delete(name=None):  # pragma: no cover - requires a GUI session
    name = _config_target(name, tr("Delete Configuration"))
    if not name:
        return None
    return _config_call("PARAM.CONFIG.DELETE", tr("Delete %s") % name, name=name)


def _config_cell_edited(item):  # pragma: no cover - requires a GUI session
    """A table edit is PARAM.CONFIG.UPDATE on that column's configuration only."""
    QtCore, _ = _qt()
    dock = _find_dock(_DOCK_NAME)
    if dock is None:
        return
    model, names = dock._foamcad_config_model, dock._foamcad_config_names
    if item.row() >= len(model) or item.column() >= len(names):
        return
    spec, name = model[item.row()], names[item.column()]
    if spec["kind"] == "param":
        try:
            payload, _shown = cell_value(spec["row"], item.text())
        except ValueError as exc:
            _status("%s: %s" % (spec["label"], exc))
            refresh_configs()
            return
        _config_call("PARAM.CONFIG.UPDATE", tr("Update %s") % name, name=name, values={spec["key"]: payload})
    elif spec["kind"] == "suppress":
        current = {m["key"] for m in model if m["kind"] == "suppress" and m["cells"][name]}
        if item.checkState() == QtCore.Qt.Checked:
            current.add(spec["key"])
        else:
            current.discard(spec["key"])
        _config_call("PARAM.CONFIG.UPDATE", tr("Update %s") % name, name=name, suppressed=sorted(current))
    else:
        _config_call("PARAM.CONFIG.UPDATE", tr("Update %s") % name, name=name, properties={spec["key"]: item.text()})


# ------------------------------------------------------- the equations grid (PM-4)

_EQ_COLUMNS = ("Name", "Formula", "Evaluates to", "Used by")
_EQ_FORMULA = 1


def _word_completer(words, parent):  # pragma: no cover - requires a GUI session
    """A completer that completes the word under the cursor, not the whole line."""
    import re  # noqa: PLC0415

    _, QtGui = _qt()

    class _Words(QtGui.QCompleter):
        def splitPath(self, path):  # noqa: N802 - Qt API
            return [re.split(r"[^A-Za-z0-9_]", path)[-1]]

        def pathFromIndex(self, index):  # noqa: N802 - Qt API
            chosen = super().pathFromIndex(index)
            text = self.widget().text()
            head = re.match(r"^(.*?)[A-Za-z0-9_]*$", text, re.S).group(1)
            return head + chosen

    completer = _Words(sorted(set(words)), parent)
    completer.setCaseSensitivity(_qt()[0].Qt.CaseInsensitive)
    return completer


class _FormulaDelegate:  # pragma: no cover - requires a GUI session
    """Factory for the Formula cell editor: a line edit with word completion and a live 'evaluates to'."""

    @staticmethod
    def make(parent, table):
        _, QtGui = _qt()

        class _Delegate(QtGui.QStyledItemDelegate):
            def createEditor(self, widget, option, index):  # noqa: N802 - Qt API
                editor = QtGui.QLineEdit(widget)
                editor.setObjectName("FoamCADParamEq_editor")
                rows = parameter_rows()
                editor.setCompleter(_word_completer(_equations.completions(rows), editor))
                name = _equation_export_name(index.row())

                def live(text):
                    shown, problem = _equations.preview(parameter_rows(), name, text)
                    result = table.item(index.row(), _EQ_FORMULA + 1)
                    if result is not None:
                        result.setText(shown or ("" if not problem else "?"))
                    editor.setToolTip(problem or ("= " + shown if shown else ""))
                    editor.setStyleSheet("color: #c0392b;" if problem else "")

                editor.textChanged.connect(live)
                return editor

        return _Delegate(parent)


def _equation_export_name(row_index):  # pragma: no cover - requires a GUI session
    QtCore, _ = _qt()
    dock = _find_dock(_DOCK_NAME)
    item = dock._foamcad_equations.item(row_index, 0) if dock is not None else None
    return item.data(QtCore.Qt.UserRole) if item is not None else ""


def _build_equations_group(body, layout, dock):  # pragma: no cover - requires a GUI session
    """Name / Formula / Evaluates to for every parameter, with completion, a live result and a dependents view."""
    QtCore, QtGui = _qt()
    group = QtGui.QGroupBox(tr("Equations"), body)
    group.setObjectName("FoamCADParamEquations")
    box = QtGui.QVBoxLayout(group)
    table = QtGui.QTableWidget(0, len(_EQ_COLUMNS), group)
    table.setObjectName("FoamCADParamEq_table")
    table.setHorizontalHeaderLabels([tr("Name", disambiguation="table column")] + [tr(c) for c in _EQ_COLUMNS[1:]])
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QtGui.QAbstractItemView.SelectRows)
    table.setSelectionMode(QtGui.QAbstractItemView.SingleSelection)
    table.setEditTriggers(QtGui.QAbstractItemView.DoubleClicked | QtGui.QAbstractItemView.EditKeyPressed)
    table.setMaximumHeight(170)
    table.setToolTip(tr("Double-click a Formula to edit it: parameter names, functions and units complete as you "
                     "type, and Evaluates to shows the result before you press Enter. An empty formula makes "
                     "the parameter independent. Used by lists the parameters that read this one."))
    table.setItemDelegateForColumn(_EQ_FORMULA, _FormulaDelegate.make(table, table))
    table.itemChanged.connect(_equation_edited)
    box.addWidget(table)
    row = QtGui.QHBoxLayout()
    for label, slot, tip, name in (
        ("Add Equation...", lambda: add_equation(), "Define a new driven parameter: a name and a formula", "add"),
        ("Link Value...", lambda: link_value(),
         "Make the selected parameter equal to another of the same dimension (its formula becomes that name)", "link"),
    ):
        button = QtGui.QPushButton(tr(label), group)
        button.setObjectName("FoamCADParamEq_" + name)
        button.setToolTip(tr(tip))
        button.clicked.connect(lambda *_, call=slot: call())
        row.addWidget(button)
    row.addStretch(1)
    box.addLayout(row)
    layout.addWidget(group)
    dock._foamcad_equations = table


def refresh_equations():  # pragma: no cover - requires a GUI session
    QtCore, QtGui = _qt()
    dock = _find_dock(_DOCK_NAME)
    table = getattr(dock, "_foamcad_equations", None) if dock is not None else None
    if table is None:
        return
    rows = parameter_rows() if FoamApp.ActiveDocument is not None else []
    table.blockSignals(True)
    table.setRowCount(0)
    for equation in _equations.equation_rows(rows):
        index = table.rowCount()
        table.insertRow(index)
        used = ", ".join(equation["dependents"])
        for column, text in enumerate((equation["name"], equation["formula"], equation["evaluates_to"], used)):
            item = QtGui.QTableWidgetItem(text)
            flags = item.flags() & ~QtCore.Qt.ItemIsEditable
            if column == 0:
                item.setData(QtCore.Qt.UserRole, equation["export_name"])
            if column == _EQ_FORMULA:
                flags |= QtCore.Qt.ItemIsEditable
                item.setToolTip(equation["error"] or tr("Double-click to edit the formula"))
                if equation["error"]:
                    item.setForeground(QtGui.QBrush(QtGui.QColor("#c0392b")))
            if column == 3 and used:
                item.setToolTip(tr("Changing %s changes: %s") % (equation["name"], used))
            item.setFlags(flags)
            table.setItem(index, column, item)
    table.blockSignals(False)
    table.resizeColumnsToContents()


def _equation_edited(item):  # pragma: no cover - requires a GUI session
    """A committed Formula cell: PARAM.REPLACE when it is valid, refused inline (and restored) when it is not."""
    dock = _find_dock(_DOCK_NAME)
    if dock is None or item.column() != _EQ_FORMULA:
        return
    name = _equation_export_name(item.row())
    rows = parameter_rows()
    row = next((r for r in rows if r.get("export_name") == name), None)
    if row is None:
        return
    text = item.text().strip()
    if text == str(row.get("formula") or ""):
        return
    shown, problem = _equations.preview(rows, name, text)
    if problem:
        _status(tr("%s: formula not changed: %s") % (row.get("display_name", name), problem))
        refresh_equations()
        return
    def done(result):
        refresh()
        if result is not None and result.succeeded:
            _status("%s = %s" % (row.get("display_name", name), shown or tr("(independent)")))
        else:
            _status(tr("PARAM.REPLACE %s: %s") % (name, outcome_text(result)))

    call(invoke, "PARAM.REPLACE", done, parameter=name, formula=text)


def add_equation(name=None, formula=None):  # pragma: no cover - requires a GUI session
    """PARAM.REGISTER for a new driven parameter: a name and a formula, checked live."""
    _, QtGui = _qt()
    rows = parameter_rows()
    if name is None or formula is None:
        dialog, layout, form = _dialog(tr("Add equation"))
        dialog.setObjectName("FoamCADParamAddEquation")
        field = QtGui.QLineEdit(dialog)
        field.setObjectName("FoamCADParamAddEq_name")
        expression = QtGui.QLineEdit(dialog)
        expression.setObjectName("FoamCADParamAddEq_formula")
        expression.setCompleter(_word_completer(_equations.completions(rows), expression))
        result = QtGui.QLabel("", dialog)
        result.setObjectName("FoamCADParamAddEq_result")
        result.setWordWrap(True)

        def live(*_):
            shown, problem = _equations.preview(rows, "", expression.text())
            result.setText(problem if problem else ("= " + shown if shown else ""))
            result.setStyleSheet("color: #c0392b;" if problem else "")

        expression.textChanged.connect(live)
        form.addRow(tr("Name"), field)
        form.addRow(tr("Formula"), expression)
        form.addRow(tr("Evaluates to"), result)
        _ok_cancel(dialog, layout)
        from .options_host import document_left  # noqa: PLC0415

        before = FoamApp.ActiveDocument  # BUG-5047
        if dialog.exec() != QtGui.QDialog.Accepted or document_left(before):
            return None
        name, formula = field.text(), expression.text()
    try:
        params = _equations.new_equation(rows, name, formula)
    except ValueError as exc:
        _tell_inline(tr("Equation not added"), kernel_words(exc), icon="warning")
        return None
    unit = _equations._SHOWN_UNIT.get(params["dimension"], "")
    from foamcad.facade import Quantity  # noqa: PLC0415

    value = Quantity(float(params.pop("value")), unit or "ratio")
    def done(result):
        refresh()
        _status(tr("PARAM.REGISTER %s: %s") % (name, outcome_text(result)))

    return call(invoke, "PARAM.REGISTER", done, value=value, **params)


def link_value(target=None, source=None):  # pragma: no cover - requires a GUI session
    """PM-4's "link values" shortcut: target's formula becomes source's name."""
    _, QtGui = _qt()
    rows = parameter_rows()
    if target is None:
        chosen = _selected_or_chosen(tr("Link value"))
        if chosen is None:
            return None
        target = chosen.get("export_name", "")
    if source is None:
        peers = [r for r in rows if r.get("export_name") != target
                 and str(r.get("dimension") or "scalar") == str(next(
                     (x.get("dimension") for x in rows if x.get("export_name") == target), "") or "scalar")]
        if not peers:
            _tell_inline(tr("Nothing to link to"), tr("No other parameter has the same dimension."),
                         icon="information")
            return None
        picked = _choose_parameter(peers, tr("Link %s to") % target)
        if picked is None:
            return None
        source = picked.get("export_name", "")
    try:
        formula = _equations.link_formula(rows, target, source)
    except ValueError as exc:
        _tell_inline(tr("Not linked"), kernel_words(exc), icon="warning")
        return None
    def done(result):
        refresh()
        _status(tr("%s linked to %s: %s") % (target, source, outcome_text(result)))

    return call(invoke, "PARAM.REPLACE", done, parameter=target, formula=formula)


# --------------------------------------------------- parameter study (PM-9)


def _build_study_group(body, layout, dock):  # pragma: no cover - requires a GUI session
    """The Parameter Study section: axes to sweep, Run, and the results table."""
    QtCore, QtGui = _qt()
    group = QtGui.QGroupBox(tr("Parameter Study"), body)
    group.setObjectName("FoamCADParamStudy")
    box = QtGui.QVBoxLayout(group)
    axes = QtGui.QTableWidget(0, 4, group)
    axes.setObjectName("FoamCADParamStudy_axes")
    axes.setHorizontalHeaderLabels([tr("Parameter"), tr("Start"), tr("Stop"), tr("Steps")])
    axes.verticalHeader().setVisible(False)
    axes.setMaximumHeight(110)
    axes.setToolTip(tr("One row per swept parameter. Start and Stop are typed like a Value cell (10, 2 in); "
                    "Steps counts both ends. The points are the grid of all rows."))
    box.addWidget(axes)
    row = QtGui.QHBoxLayout()
    for label, slot, tip in (
        ("Add Axis", lambda: study_add_axis(), "Sweep another parameter"),
        ("Remove Axis", lambda: study_remove_axis(), "Stop sweeping the selected row's parameter"),
    ):
        button = QtGui.QPushButton(tr(label), group)
        button.setObjectName("FoamCADParamStudy_" + label.lower().replace(" ", "_"))
        button.setToolTip(tr(tip))
        button.clicked.connect(lambda *_, call=slot: call())
        row.addWidget(button)
    every = QtGui.QCheckBox(tr("Run in every configuration"), group)
    every.setObjectName("FoamCADParamStudy_all_configs")
    every.setToolTip(tr("Apply each point on top of each configuration's values and suppression"))
    row.addWidget(every)
    box.addLayout(row)
    # PARAM.STUDY.RUN options: what is measured (mass needs a density) and the point limit.
    row = QtGui.QHBoxLayout()
    measure_boxes = {}
    for key, label, tip, ticked in (
        ("volume", "Volume", "Record the summed volume (mm3) per point", True),
        ("area", "Area", "Record the summed surface area (mm2) per point", True),
        ("faces", "Faces", "Record the face count per point", False),
        ("mass", "Mass", "Record mass (g) = volume x density; needs a density", False),
    ):
        check = QtGui.QCheckBox(tr(label), group)
        check.setObjectName("FoamCADParamStudy_measure_" + key)
        check.setToolTip(tr(tip))
        check.setChecked(ticked)
        measure_boxes[key] = check
        row.addWidget(check)
    density = number_spin_box(group)
    density.setObjectName("FoamCADParamStudy_density")
    density.setDecimals(9)
    density.setRange(0.0, 1.0)
    density.setSingleStep(0.0001)
    density.setValue(0.00785)  # steel, g/mm3
    density.setSuffix(" g/mm3")
    density.setToolTip(tr("Material density for the Mass measure, grams per cubic millimetre "
                       "(steel 0.00785, aluminium 0.0027)"))
    density.setEnabled(False)
    measure_boxes["mass"].toggled.connect(density.setEnabled)
    row.addWidget(density)
    max_points = QtGui.QSpinBox(group)
    max_points.setObjectName("FoamCADParamStudy_max_points")
    max_points.setRange(1, 5000)
    max_points.setValue(500)
    max_points.setPrefix(tr("Max points") + " ")
    max_points.setToolTip(tr("Most design points (points x configurations) one run may hold; at most 5000"))
    row.addWidget(max_points)
    box.addLayout(row)
    # PLAN-024 W3-H (BUG-2758): the rest of PARAM.STUDY.RUN -- objects, points, export_path -- in a collapsed
    # group that says when it holds a value (wave rule, BUG-2739 lesson).
    more = QtGui.QCheckBox(tr("Advanced study options"), group)
    more.setObjectName("FoamCADParamStudy_advanced")
    box.addWidget(more)
    extra = QtGui.QWidget(group)
    extra.setObjectName("FoamCADParamStudy_advanced_body")
    extra_form = QtGui.QFormLayout(extra)
    extra_form.setContentsMargins(0, 0, 0, 0)
    objects = QtGui.QLineEdit(extra)
    objects.setObjectName("FoamCADParamStudy_objects")
    objects.setPlaceholderText(tr("every solid (default); or names, comma separated"))
    objects.setToolTip(tr("The objects whose volume, area, faces and mass are measured per point"))
    use_selection = QtGui.QPushButton(tr("Use selection"), extra)
    use_selection.setObjectName("FoamCADParamStudy_objects_from_selection")
    use_selection.clicked.connect(lambda *_: objects.setText(", ".join(
        dict.fromkeys(o.Name for o in FoamGui.Selection.getSelection()))))
    pair = QtGui.QHBoxLayout()
    pair.addWidget(objects)
    pair.addWidget(use_selection)
    extra_form.addRow(tr("Measured objects"), pair)
    points = QtGui.QPlainTextEdit(extra)
    points.setObjectName("FoamCADParamStudy_points")
    points.setMaximumHeight(70)
    points.setPlaceholderText(tr("one design point per line, e.g. width = 20 mm, height = 5 mm; "
                                 "when given, these points run instead of the axes"))
    extra_form.addRow(tr("Design points"), points)
    export = QtGui.QLineEdit(extra)
    export.setObjectName("FoamCADParamStudy_export_path")
    export.setPlaceholderText(tr("optional .csv or .json written when the run ends"))
    browse = QtGui.QPushButton(tr("Browse..."), extra)
    browse.setObjectName("FoamCADParamStudy_export_browse")

    def pick_export():
        try:
            from .options_host import file_dialog  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from options_host import file_dialog  # type: ignore[no-redef]  # noqa: PLC0415
        path = file_dialog("save", extra, tr("Study results"), "CSV (*.csv);;JSON (*.json)", key="study")
        if path:
            export.setText(path)

    browse.clicked.connect(lambda *_: pick_export())
    pair = QtGui.QHBoxLayout()
    pair.addWidget(export)
    pair.addWidget(browse)
    extra_form.addRow(tr("Export to"), pair)
    box.addWidget(extra)
    extra.setVisible(False)
    more.toggled.connect(extra.setVisible)

    def mark(*_):
        held = bool(objects.text().strip() or points.toPlainText().strip() or export.text().strip())
        more.setText(tr("Advanced study options (changed)") if held else tr("Advanced study options"))
        more.setProperty("foamcadChanged", held)

    for signal in (objects.textChanged, points.textChanged, export.textChanged):
        signal.connect(mark)
    row = QtGui.QHBoxLayout()
    for label, slot, tip in (
        ("Run Study", lambda: study_run(),
         "Run every point (PARAM.STUDY.RUN). Esc cancels; the model ends as it started."),
        ("Export CSV...", lambda: study_export("csv"), "Save the results table as CSV"),
        ("Export JSON...", lambda: study_export("json"), "Save the whole result as JSON"),
    ):
        button = QtGui.QPushButton(tr(label), group)
        button.setObjectName("FoamCADParamStudy_" + label.strip(".").lower().replace(" ", "_"))
        button.setToolTip(tr(tip))
        button.clicked.connect(lambda *_, call=slot: call())
        row.addWidget(button)
    box.addLayout(row)
    summary = QtGui.QLabel("", group)
    summary.setObjectName("FoamCADParamStudy_summary")
    summary.setWordWrap(True)
    box.addWidget(summary)
    results = QtGui.QTableWidget(0, 0, group)
    results.setObjectName("FoamCADParamStudy_results")
    results.setMinimumHeight(140)
    results.setEditTriggers(QtGui.QAbstractItemView.NoEditTriggers)
    results.verticalHeader().setVisible(False)
    box.addWidget(results)
    note = QtGui.QLabel(group)
    tool_guidance.set_note(
        note, tr("Each point rebuilds the model and records the ticked measures."),
        tr("Each point rebuilds the model and records the ticked measures. A point that is out of range or does not "
        "rebuild is marked failed (hover for the reason) and skipped; the model and every configuration end "
        "exactly as they started, so a run leaves no net change."))
    note.setWordWrap(True)
    box.addWidget(note)
    layout.addWidget(group)
    dock._foamcad_study_axes = axes
    dock._foamcad_study_all = every
    dock._foamcad_study_measures = measure_boxes
    dock._foamcad_study_density = density
    dock._foamcad_study_max_points = max_points
    dock._foamcad_study_objects = objects
    dock._foamcad_study_points = points
    dock._foamcad_study_export = export
    dock._foamcad_study_advanced = more
    # ui_state(panel="FoamCADParamStudy") names each control by the PARAM.STUDY.RUN key it sets.
    group._foamcad_fields = {"grid": axes, "configurations": every, "measures": measure_boxes["volume"],
                             "density_g_per_mm3": density, "max_points": max_points, "objects": objects,
                             "points": points, "export_path": export}
    dock._foamcad_study_summary = summary
    dock._foamcad_study_results = results
    dock._foamcad_study_result = None


def _settable_rows():  # pragma: no cover - requires a GUI session
    return [r for r in (parameter_rows() if FoamApp.ActiveDocument is not None else [])
            if not r.get("formula") and r.get("type") in ("continuous", "integer", "discrete")]


def study_add_axis(parameter=None, start=None, stop=None, steps=3):  # pragma: no cover - requires a GUI session
    """Add a row to the axis table; defaults to the next parameter not yet swept."""
    _, QtGui = _qt()
    show_parameters_panel()
    dock = _find_dock(_DOCK_NAME)
    table = dock._foamcad_study_axes
    rows = _settable_rows()
    if not rows:
        _status(tr("register a parameter first: nothing to sweep"))
        return None
    used = {table.cellWidget(r, 0).currentData() for r in range(table.rowCount())}
    row = next((r for r in rows if r["export_name"] == parameter), None) or next(
        (r for r in rows if r["export_name"] not in used), rows[0])
    unit = canonical_unit(row)
    value = float(row.get("value", 0.0) or 0.0)
    index = table.rowCount()
    table.insertRow(index)
    combo = QtGui.QComboBox(table)
    combo.setObjectName("FoamCADParamStudy_parameter_%d" % index)
    for r in rows:
        combo.addItem(r["export_name"], r["export_name"])
    combo.setCurrentIndex(max(0, combo.findData(row["export_name"])))
    table.setCellWidget(index, 0, combo)
    table.setItem(index, 1, QtGui.QTableWidgetItem(start or ("%g %s" % (value, unit)).strip()))
    table.setItem(index, 2, QtGui.QTableWidgetItem(
        stop or ("%g %s" % (value * 1.5 if value else 1.0, unit)).strip()))
    table.setItem(index, 3, QtGui.QTableWidgetItem(str(steps)))
    return index


def study_remove_axis():  # pragma: no cover - requires a GUI session
    dock = _find_dock(_DOCK_NAME)
    if dock is None:
        return
    table = dock._foamcad_study_axes
    index = table.currentRow() if table.currentRow() >= 0 else table.rowCount() - 1
    if index >= 0:
        table.removeRow(index)


def _axes_from_table(dock):  # pragma: no cover - requires a GUI session
    table = dock._foamcad_study_axes

    def text(r, c):
        item = table.item(r, c)
        return item.text() if item is not None else ""

    return [{"parameter": table.cellWidget(r, 0).currentData(), "start": text(r, 1), "stop": text(r, 2),
             "count": text(r, 3)} for r in range(table.rowCount())]


def _study_scheduled():
    """True when a study would be submitted to a worker (a scheduler is attached and not forced inline)."""
    import os  # noqa: PLC0415

    try:
        from .commands_param import session  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from commands_param import session  # noqa: PLC0415
    doc = FoamApp.ActiveDocument
    return (doc is not None and os.environ.get("FOAMCAD_EXECUTION", "") != "inline"
            and getattr(session(doc), "scheduler", None) is not None)


def _receipt_type():
    from foamcad.sched.tasks import Receipt  # noqa: PLC0415

    return Receipt


class _ProgressToken:  # pragma: no cover - requires a GUI session
    """The cancellation token the Facade polls once per design point.

    Each poll advances the progress dialog, lets Qt handle events (the dialog's Cancel button and Esc),
    and reports whether the user cancelled."""

    def __init__(self, dialog, total):
        self._dialog, self._total, self._polls = dialog, total, 0
        self._cancelled = False
        dialog.canceled.connect(self._cancel)
        dialog.rejected.connect(self._cancel)  # Esc rejects the dialog; the Cancel button emits canceled

    def _cancel(self):
        self._cancelled = True

    @property
    def is_cancelled(self):
        self._polls += 1
        self._dialog.setValue(min(self._polls, self._total))
        _qt()[1].QApplication.processEvents()
        return self._cancelled or self._dialog.wasCanceled()


def study_run(axes=None, all_configs=None):  # pragma: no cover - requires a GUI session
    """PARAM.STUDY.RUN for the axis table (or `axes`); Esc / Cancel stops it and the model is untouched."""
    QtCore, QtGui = _qt()
    show_parameters_panel()
    dock = _find_dock(_DOCK_NAME)
    table = dock._foamcad_study_axes
    if axes is not None:
        table.setRowCount(0)
        for axis in axes:
            study_add_axis(axis["parameter"], axis.get("start"), axis.get("stop"), axis.get("count", 3))
    try:
        from .commands_param import run_study, study_request  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from commands_param import run_study, study_request  # noqa: PLC0415
    typed_points = getattr(dock, "_foamcad_study_points", None)
    typed_points = typed_points.toPlainText() if typed_points is not None and axes is None else ""
    try:
        if typed_points.strip():
            # BUG-2758: explicit design points run instead of the axes' grid (the Facade takes one or the other).
            points = study_points(typed_points, parameter_rows())
            grid = None
        else:
            if axes is None and table.rowCount() == 0:
                study_add_axis()
            points = None
            grid = study_request(_axes_from_table(dock), parameter_rows())
    except ValueError as exc:
        _status(tr("study: %s") % kernel_words(exc))
        return None
    params = {"grid": grid} if grid is not None else {"points": points}
    chosen_objects = name_list(dock._foamcad_study_objects.text()) if hasattr(dock, "_foamcad_study_objects") \
        else []
    if chosen_objects:
        params["objects"] = chosen_objects
    export_to = dock._foamcad_study_export.text().strip() if hasattr(dock, "_foamcad_study_export") else ""
    problem = export_path_problem(export_to)
    if problem:
        _status(tr("study: %s") % problem)
        return None
    if export_to:
        params["export_path"] = export_to
    ticked = [k for k, box in dock._foamcad_study_measures.items() if box.isChecked()]
    if not ticked:
        _status(tr("study: tick at least one measure"))
        return None
    params["measures"] = ticked
    if "mass" in ticked:
        if dock._foamcad_study_density.value() <= 0:
            _status(tr("study: the Mass measure needs a density above 0 g/mm3"))
            return None
        params["density_g_per_mm3"] = float(dock._foamcad_study_density.value())
    params["max_points"] = int(dock._foamcad_study_max_points.value())
    every = dock._foamcad_study_all.isChecked() if all_configs is None else bool(all_configs)
    note = ""
    if every:
        names = [c["name"] for c in configuration_rows()]
        if names:
            params["configurations"] = names
        else:  # D-B059-3: it refused in a line far from the button, so Run Study seemed to do nothing
            note = tr("No configurations are defined, so the study ran on the model as it stands.")
    total = 1
    for spec in (grid or {}).values():
        total *= spec["count"]
    total *= len(points) if points is not None else 1
    total *= len(params.get("configurations", [None]))
    dialog = QtGui.QProgressDialog("Running %d design points... (Esc cancels)" % total, "Cancel", 0, total,
                                   _window())
    dialog.setObjectName("FoamCADParamStudy_progress")
    dialog.setWindowTitle(tr("Parameter Study"))
    dialog.setWindowModality(QtCore.Qt.ApplicationModal)
    dialog.setMinimumDuration(0)
    dialog.setAutoClose(False)
    dialog.setAutoReset(False)
    dialog.show()
    settled = [False]

    def settle(result, table=None):
        # Runs once: from `then` (the study was adopted) or from the receipt's done callback (cancelled,
        # crashed, refused: no result, so `then` is not called). `table` is a chunked run's merged table.
        if settled[0]:
            return
        settled[0] = True
        try:
            dialog.close()
            dialog.deleteLater()
        except RuntimeError:  # already deleted with its parent
            pass
        payload = table if table is not None else (
            artifact_payload(result, "parameter_study") if result is not None and result.succeeded else None)
        if payload is None:
            # BUG-770: a cancelled run is rolled back, but the rows it had already run are kept and shown.
            # In-process (inline) that is the module's partial table; a scheduled run is chunked (BUG-2212),
            # so its finished chunks arrive as `table`.
            from foamcad.param import study as _study  # noqa: PLC0415

            payload = _study.take_partial()
        dock._foamcad_study_result = payload
        _render_study(dock, payload)
        refresh()
        refused = ""
        if payload is None or (result is not None and not result.succeeded and not result.needs_review):
            # F-12-24: a chunked study always has a table, an empty one for a refused study; it hid the reason
            refused = tr("study: %s") % outcome_text(result)
            _status(refused)
        elif payload.get("export_error"):
            refused = tr("The results could not be written to %s") % payload["export_error"]
            _status(refused)
        if note or refused:
            summary = dock._foamcad_study_summary
            summary.setText("\n".join(t for t in (summary.text(), refused, note) if t))

    if _study_scheduled():
        # BUG-2212: scheduled, the study runs as chunks of design points; Cancel keeps the finished chunks and
        # the bar counts points done / total.
        from foamcad.replica.task_study import StudyRun  # noqa: PLC0415

        try:
            chunked = StudyRun(params, lambda chunk, then: run_study(chunk, None, then=then),
                               on_progress=lambda done, of: dialog.setValue(done),
                               on_done=lambda table, result: settle(result, table))
        except ValueError as exc:  # StudyError: malformed or over max_points; nothing was submitted
            settled[0] = True
            dialog.close()
            dialog.deleteLater()
            _status(tr("study: %s") % kernel_words(exc))
            return None
        dialog.setRange(0, chunked.total)
        dialog.setValue(0)
        dialog.canceled.connect(chunked.cancel)
        dialog.rejected.connect(chunked.cancel)
        return chunked.start()
    outcome = run_study(params, _ProgressToken(dialog, total), then=settle)
    if isinstance(outcome, _receipt_type()):
        # Scheduled: no per-point progress crosses the process boundary, so the bar is busy; Cancel kills the worker.
        dialog.setRange(0, 0)
        dialog.canceled.connect(lambda: outcome.cancel())
        dialog.rejected.connect(lambda: outcome.cancel())
        outcome.add_done_callback(lambda receipt: settle(receipt.result))
    return outcome


def _render_study(dock, payload):  # pragma: no cover - requires a GUI session
    _, QtGui = _qt()
    results, summary = dock._foamcad_study_results, dock._foamcad_study_summary
    results.setRowCount(0)
    results.setColumnCount(0)
    if payload is None:
        summary.setText("")
        return
    try:
        from .commands_param import study_table  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from commands_param import study_table  # noqa: PLC0415
    head, rows = study_table(payload)
    results.setColumnCount(len(head))
    results.setHorizontalHeaderLabels(head)
    results.setRowCount(len(rows))
    for r, spec in enumerate(rows):
        for c, text in enumerate(spec["cells"]):
            item = QtGui.QTableWidgetItem(text)
            if spec["failed"]:
                item.setBackground(QtGui.QColor(255, 205, 205))
                item.setForeground(QtGui.QColor(110, 0, 0))
                item.setToolTip(spec["tip"] or tr("failed"))
            results.setItem(r, c, item)
    s = payload["summary"]
    if payload.get("partial"):
        summary.setText(tr("Cancelled: %d of %d points ran (%d ok, %d failed); the table keeps them. "
                        "The model is as it was before the run.") % (
                            s["ok"] + s["failed"], s["points"], s["ok"], s["failed"]))
    else:
        summary.setText(tr("%d points: %d ok, %d failed. The model is as it was before the run.") % (
            s["points"], s["ok"], s["failed"]))
    _status(tr("study: %s") % summary.text())


def study_export(kind="csv", path=None):  # pragma: no cover - requires a GUI session
    """Write the last result to .csv or .json (a file write, not a model change)."""
    from foamcad.param import study  # noqa: PLC0415

    dock = _find_dock(_DOCK_NAME)
    payload = getattr(dock, "_foamcad_study_result", None) if dock is not None else None
    if payload is None:
        _status(tr("study: run a study first"))
        return None
    if not path:
        try:
            from .options_host import file_dialog  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from options_host import file_dialog  # type: ignore[no-redef]  # noqa: PLC0415
        path = file_dialog("save", _window(), tr("Export Study"), tr("%s files (*.%s)") % (kind.upper(), kind),
                           key="study", name="study." + kind)
        if not path:
            return None
    if not str(path).lower().endswith("." + kind):
        path = "%s.%s" % (path, kind)
    study.write(path, payload)
    _status(tr("study: exported %d rows to %s") % (len(payload["rows"]), path))  # i18n-ok: the path is data
    return path


# ------------------------------------------------------------ entry points


def entry_points():
    """Name -> callable, for `commands_param`'s toolbar commands.

    A table rather than ten imports: the command classes carry the matrix row
    and the disclosure, this module carries the Qt, and the join between them
    is one dictionary that a test can assert is complete.
    """
    return {
        "panel": show_parameters_panel,
        "register": register_parameter,
        "bind_property": bind_property,
        "bind_sketch": bind_sketch,
        "bind_spreadsheet": bind_spreadsheet,
        "bind_direct_edit": bind_direct_edit,
        # TI-F-018: both are the panel's own value column now.
        "set_value": edit_values,
        "regenerate": edit_values,
        "compare": compare,
        "study_contract": study_contract,
        "replace": replace_parameter,
        "unregister": unregister_parameter,
        "rename": rename_parameter,
        "register_batch": register_batch,
        "config_activate": config_activate,
        "config_add": config_add,
        "config_edit": config_edit,
        "config_delete": config_delete,
        "config_import_table": config_import_table,
        "study_run": study_run,
    }


def _choice_combo(parent):  # pragma: no cover - GUI
    """BUG-2459: a combo of fixed words, drawn as tr(word) and read (currentText/setCurrentText/findText) as the
    word itself; readers connect currentIndexChanged, never currentTextChanged (options_host.choice_combo)."""
    try:
        from .options_host import choice_combo  # noqa: PLC0415
    except ImportError:
        from options_host import choice_combo  # type: ignore[no-redef]  # noqa: PLC0415
    return choice_combo(parent)
